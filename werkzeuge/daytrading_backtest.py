"""Prüft eine einfache Daytrading-Regel mit alten Minutenkursen (nur lesen, keine Nachrichten, keine Orders).

Regel: Ausbruch aus der Spanne der ersten 30 Handelsminuten, siehe trader/daytrading.py.

Aufruf: python werkzeuge/daytrading_backtest.py [config.toml] [--werte SPY QQQ] [--zeitraum 5y] [--kosten 0.02]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trader.config import load_config  # noqa: E402
from trader.data import AlpacaDaten, period_start  # noqa: E402
from trader.daytrading import Regel, alle_trades, auswerten, max_rueckgang, urteil  # noqa: E402
from trader.minuten import MinutenDaten  # noqa: E402

KOSTENSTUFEN = (0.0, 0.01, 0.02, 0.05)


def zahl(x: float, stellen: int = 1, vorzeichen: bool = True) -> str:
    return f"{x:{'+' if vorzeichen else ''}.{stellen}f}".replace(".", ",")


def zeile(name: str, e) -> str:
    return (f"  {name:<18}{zahl(e.gesamt * 100):>8} %{zahl(e.max_rueckgang * 100):>10} %{e.trades:>8}"
            f"{zahl(e.treffer * 100, 0, False):>9} %{zahl(e.mittel * 100, 3):>11} %")


def bericht(symbol: str, bars: pd.DataFrame, sitzungen: list, schlusskurse: pd.Series, kosten: float) -> str:
    """schlusskurse: bereinigte Tageskurse für den Vergleich mit Kaufen & Halten."""
    trades, tage, ausgelassen = alle_trades(bars, sitzungen, Regel())
    if len(tage) < 2:
        raise ValueError("zu wenige vollständige Handelstage")
    mitte = tage[len(tage) // 2]
    h1, h2 = [t for t in trades if t.tag < mitte], [t for t in trades if t.tag >= mitte]
    n1 = sum(t < mitte for t in tage)

    ganz = auswerten(trades, len(tage), kosten)
    e1, e2 = auswerten(h1, n1, kosten), auswerten(h2, len(tage) - n1, kosten)
    halten = schlusskurse[(schlusskurse.index >= tage[0]) & (schlusskurse.index <= tage[-1])]
    halten = halten / halten.iloc[0]

    z = [f"{symbol}: {len(tage)} Handelstage, {tage[0]:%d.%m.%Y} bis {tage[-1]:%d.%m.%Y}"
         + (f" ({ausgelassen} Tage mit Kurslücken ausgelassen)" if ausgelassen else ""),
         f"  {'':<18}{'gesamt':>10}{'Rückgang':>12}{'Trades':>8}{'im Plus':>11}{'je Trade':>13}"]
    for k in sorted({*KOSTENSTUFEN, kosten}):
        z.append(zeile(f"Kosten {zahl(k, 2, False)} %", auswerten(trades, len(tage), k)))
    z += [f"  Aufgeteilt, bei Kosten {zahl(kosten, 2, False)} %:",
          zeile("1. Hälfte", e1), zeile("2. Hälfte", e2),
          f"  {'Kaufen & Halten':<18}{zahl((halten.iloc[-1] - 1) * 100):>8} %"
          f"{zahl(max_rueckgang(halten.to_numpy()) * 100):>10} %",
          f"  Am Stop-Loss verkauft: {ganz.stops} von {ganz.trades} Trades. t-Wert {zahl(ganz.t_wert)} "
          f"(ab etwa 2 kaum noch Zufall)",
          f"  Urteil: {urteil(ganz, e1, e2, float(halten.iloc[-1] - 1))}"]
    return "\n".join(z)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Daytrading-Backtest (nur Rechnung, kein Handel)")
    ap.add_argument("config", nargs="?", default="config.toml")
    ap.add_argument("--werte", nargs="+", default=["SPY", "QQQ"], help="US-Kürzel (Standard: SPY QQQ)")
    ap.add_argument("--zeitraum", default="5y", help="z. B. 6mo, 2y, 5y, max (Standard: 5y)")
    ap.add_argument("--kosten", type=float, default=0.02, help="Spread und Slippage je Kauf/Verkauf in Prozent")
    ap.add_argument("--speicher", default=str(Path(__file__).resolve().parents[1] / "minutendaten"),
                    help="Ordner für geladene Minutenkurse")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
        start = period_start(args.zeitraum)
        if not (cfg.api_key and cfg.api_secret):
            raise ValueError("Minutenkurse kommen von Alpaca: api_key und api_secret in [spielgeld] eintragen.")
        if args.kosten < 0:
            raise ValueError("--kosten darf nicht negativ sein.")
    except (FileNotFoundError, ValueError) as e:
        print("Einstellungsfehler:", e)
        return 2

    minuten = MinutenDaten.mit_schluesseln(cfg.api_key, cfg.api_secret, args.speicher)
    tageskurse = AlpacaDaten(cfg.api_key, cfg.api_secret)
    print("Daytrading-Backtest: Ausbruch aus der Spanne der ersten 30 Minuten, nur auf steigende Kurse\n")
    fehler = 0
    for sym in [w.strip().upper() for w in args.werte]:
        try:
            bars, sitzungen = minuten.laden(sym, start, melden=lambda t: print(t, file=sys.stderr))
            print(bericht(sym, bars, sitzungen, tageskurse.closes(sym, args.zeitraum), args.kosten) + "\n")
        except Exception as e:
            fehler += 1
            print(f"{sym}: Fehler – {e}\n")
    print("Hinweis: Voller Einsatz je Trade, ohne Steuern. Gute Ergebnisse in der Vergangenheit\n"
          "garantieren keine Gewinne in der Zukunft.")
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
