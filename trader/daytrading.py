"""Daytrading-Regel für den Backtest: Ausbruch aus der Eröffnungsspanne. Handelt nichts.

Regel je Handelstag und Wert (höchstens ein Trade, nur auf steigende Kurse):
- Spanne: Hoch und Tief der ersten 30 Minuten.
- KAUFEN, sobald eine Minute danach über dem Hoch schließt, zur Eröffnung der nächsten Minute.
- Stop-Loss am Tief der Spanne, sonst Verkauf 5 Minuten vor Börsenschluss.

Alle Zeiten sind New Yorker Börsenzeit ohne Zeitzone.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class Regel:
    spanne_min: int = 30             # Länge der Eröffnungsspanne
    kein_einstieg_vor_schluss: int = 60  # so viele Minuten vor Schluss wird nicht mehr gekauft
    ausstieg_vor_schluss: int = 5    # so viele Minuten vor Schluss wird spätestens verkauft


@dataclass(frozen=True)
class Trade:
    tag: pd.Timestamp
    einstieg_zeit: pd.Timestamp
    einstieg: float
    ausstieg_zeit: pd.Timestamp
    ausstieg: float
    grund: str  # "Stop" oder "Tagesende"

    def netto(self, kosten_pct: float) -> float:
        """Rendite nach Kosten. kosten_pct fällt beim Kauf und beim Verkauf an (0.02 = 0,02 %)."""
        k = kosten_pct / 100
        return self.ausstieg * (1 - k) / (self.einstieg * (1 + k)) - 1


def _minuten(n: int) -> pd.Timedelta:
    return pd.Timedelta(minutes=n)


def ausbruch_trade(bars: pd.DataFrame, auf: pd.Timestamp, zu: pd.Timestamp, regel: Regel) -> Trade | None:
    """Der Trade eines Tages oder None. bars: Minutenkerzen (open, high, low, close) dieses Tages."""
    ende_spanne = auf + _minuten(regel.spanne_min)
    spanne = bars[bars.index < ende_spanne]
    rest = bars[bars.index >= ende_spanne]
    hoch, stop = spanne["high"].max(), spanne["low"].min()

    signale = np.flatnonzero((rest["close"] > hoch).to_numpy())
    if not len(signale) or signale[0] + 1 >= len(rest):
        return None
    # Erst wenn die Minute vorbei ist, steht das Signal fest -> Kauf in der nächsten Minute
    rest = rest.iloc[signale[0] + 1:]
    start, kauf = rest.index[0], float(rest["open"].iloc[0])
    if start >= zu - _minuten(regel.kein_einstieg_vor_schluss) or kauf <= stop:
        return None

    raus = zu - _minuten(regel.ausstieg_vor_schluss)
    gehalten = rest[rest.index < raus]
    treffer = np.flatnonzero((gehalten["low"] <= stop).to_numpy())
    if len(treffer):
        kerze = gehalten.iloc[treffer[0]]
        # Eröffnet die Minute schon unter dem Stop, gibt es nur den schlechteren Kurs
        return Trade(auf.normalize(), start, kauf, gehalten.index[treffer[0]],
                     float(min(kerze["open"], stop)), "Stop")
    danach = rest[rest.index >= raus]
    if len(danach):
        return Trade(auf.normalize(), start, kauf, danach.index[0], float(danach["open"].iloc[0]), "Tagesende")
    return Trade(auf.normalize(), start, kauf, gehalten.index[-1], float(gehalten["close"].iloc[-1]), "Tagesende")


def _lueckenhaft(tag: pd.DataFrame, auf: pd.Timestamp, zu: pd.Timestamp, regel: Regel) -> bool:
    """Fehlt viel von der Eröffnung oder das Ende des Tages, wäre das Ergebnis erfunden."""
    in_spanne = int((tag.index < auf + _minuten(regel.spanne_min)).sum())
    return in_spanne < 0.9 * regel.spanne_min or tag.index[-1] < zu - _minuten(2 * regel.ausstieg_vor_schluss)


def alle_trades(bars: pd.DataFrame, sitzungen: list[tuple[pd.Timestamp, pd.Timestamp]],
                regel: Regel) -> tuple[list[Trade], list[pd.Timestamp], int]:
    """Rückgabe: Trades, ausgewertete Handelstage, Zahl der ausgelassenen Tage (lückenhafte Kurse)."""
    trades, tage, ausgelassen = [], [], 0
    for auf, zu in sitzungen:
        a, b = bars.index.searchsorted([auf, zu])
        tag = bars.iloc[a:b]
        if tag.empty or _lueckenhaft(tag, auf, zu, regel):
            ausgelassen += 1
            continue
        tage.append(auf.normalize())
        trade = ausbruch_trade(tag, auf, zu, regel)
        if trade:
            trades.append(trade)
    return trades, tage, ausgelassen


@dataclass(frozen=True)
class Ergebnis:
    tage: int
    trades: int
    stops: int
    treffer: float        # Anteil der Trades im Plus
    mittel: float         # durchschnittliche Rendite je Trade
    gesamt: float         # bei vollem Einsatz je Trade
    max_rueckgang: float
    t_wert: float         # Mittel im Verhältnis zur Streuung; ab etwa 2 kaum noch Zufall


def max_rueckgang(kapital: np.ndarray) -> float:
    """Größter Rückgang vom Höchststand, das Startkapital 1 zählt mit."""
    k = np.r_[1.0, kapital]
    return float((k / np.maximum.accumulate(k) - 1).min())


def auswerten(trades: list[Trade], tage: int, kosten_pct: float) -> Ergebnis:
    if not trades:
        return Ergebnis(tage, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0)
    r = np.array([t.netto(kosten_pct) for t in trades])
    kapital = np.cumprod(1 + r)
    streuung = r.std(ddof=1) if len(r) > 1 else 0.0
    return Ergebnis(
        tage=tage, trades=len(r), stops=sum(t.grund == "Stop" for t in trades),
        treffer=float((r > 0).mean()), mittel=float(r.mean()), gesamt=float(kapital[-1] - 1),
        max_rueckgang=max_rueckgang(kapital),
        t_wert=float(r.mean() / (streuung / len(r) ** 0.5)) if streuung > 0 else 0.0,
    )


def urteil(ganz: Ergebnis, haelfte1: Ergebnis, haelfte2: Ergebnis, halten: float) -> str:
    """Klartext-Urteil über das Ergebnis nach Kosten. halten: Rendite von Kaufen & Halten."""
    if ganz.mittel <= 0:
        return "Nach Kosten bleibt nichts übrig. Dafür lohnt sich kein Daytrading-Bot."
    if ganz.t_wert < 2 or haelfte1.mittel <= 0 or haelfte2.mittel <= 0:
        return "Kleines Plus, das aber auch Zufall sein kann. Als Grundlage für einen Bot zu schwach."
    if ganz.gesamt <= halten:
        return "Das Plus ist kaum noch Zufall, bringt aber weniger als Kaufen & Halten."
    return "Das Plus ist kaum noch Zufall und besser als Kaufen & Halten. Nächster Schritt: Test mit Spielgeld."
