"""Tests für die Daytrading-Regel (Ausbruch aus der Eröffnungsspanne) und ihre Auswertung."""
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from trader.daytrading import Regel, Trade, alle_trades, auswerten, ausbruch_trade, urteil  # noqa: E402

AUF, ZU = pd.Timestamp("2026-03-02 09:30"), pd.Timestamp("2026-03-02 16:00")


def tag(aenderungen=None, auf=AUF, zu=ZU):
    """Minutenkerzen eines Tages: Spanne 99-101, danach ruhig bei 100. aenderungen: Uhrzeit -> (o, h, l, c)."""
    idx = pd.date_range(auf, zu, freq="min", inclusive="left")
    df = pd.DataFrame({"open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0}, index=idx)
    df.loc[df.index[5]] = [100.0, 101.0, 99.0, 100.0]
    for zeit, ohlc in (aenderungen or {}).items():
        df.loc[pd.Timestamp(f"{auf.date()} {zeit}")] = [float(x) for x in ohlc]
    return df


AUSBRUCH = {"10:15": (100, 101.6, 100, 101.5), "10:16": (101.7, 101.9, 101.2, 101.8)}


# ---------- Einstieg ----------

def test_kein_ausbruch_kein_trade():
    assert ausbruch_trade(tag(), AUF, ZU, Regel()) is None


def test_einstieg_erst_zur_eroeffnung_der_naechsten_minute():
    t = ausbruch_trade(tag(AUSBRUCH), AUF, ZU, Regel())
    assert t.einstieg_zeit == pd.Timestamp("2026-03-02 10:16") and t.einstieg == 101.7


def test_nur_docht_ueber_der_spanne_reicht_nicht():
    assert ausbruch_trade(tag({"10:15": (100, 103, 100, 100.9)}), AUF, ZU, Regel()) is None


def test_ausbruch_waehrend_der_spanne_zaehlt_nicht():
    # Der Kurs um 09:50 gehört selbst zur Spanne und setzt nur ihr Hoch
    t = ausbruch_trade(tag({"09:50": (100, 105, 100, 104.9), **AUSBRUCH}), AUF, ZU, Regel())
    assert t is None


def test_kein_einstieg_in_der_letzten_stunde():
    spaet = {"15:00": (100, 101.6, 100, 101.5), "15:01": (101.7, 101.9, 101.2, 101.8)}
    assert ausbruch_trade(tag(spaet), AUF, ZU, Regel()) is None


# ---------- Ausstieg ----------

def test_ausstieg_fuenf_minuten_vor_schluss():
    t = ausbruch_trade(tag({**AUSBRUCH, "15:55": (102.5, 103, 102, 102.8)}), AUF, ZU, Regel())
    assert (t.grund, t.ausstieg, t.ausstieg_zeit) == ("Tagesende", 102.5, pd.Timestamp("2026-03-02 15:55"))


def test_verkuerzter_handelstag():
    zu = pd.Timestamp("2026-03-02 13:00")
    t = ausbruch_trade(tag(AUSBRUCH, zu=zu), AUF, zu, Regel())
    assert t.ausstieg_zeit == pd.Timestamp("2026-03-02 12:55")


def test_stop_am_tief_der_spanne():
    t = ausbruch_trade(tag({**AUSBRUCH, "11:00": (99.5, 99.6, 98.5, 99.2)}), AUF, ZU, Regel())
    assert (t.grund, t.ausstieg) == ("Stop", 99.0)


def test_kurssprung_unter_den_stop_gibt_den_schlechteren_kurs():
    t = ausbruch_trade(tag({**AUSBRUCH, "11:00": (97.0, 97.5, 96, 97)}), AUF, ZU, Regel())
    assert (t.grund, t.ausstieg) == ("Stop", 97.0)


def test_stop_gilt_schon_in_der_einstiegsminute():
    t = ausbruch_trade(tag({**AUSBRUCH, "10:16": (101.7, 101.9, 98, 99)}), AUF, ZU, Regel())
    assert (t.grund, t.ausstieg, t.ausstieg_zeit) == ("Stop", 99.0, pd.Timestamp("2026-03-02 10:16"))


# ---------- Mehrere Tage ----------

def test_alle_trades_ueberspringt_lueckenhafte_tage():
    auf2, zu2 = AUF + pd.Timedelta(days=1), ZU + pd.Timedelta(days=1)
    auf3, zu3 = AUF + pd.Timedelta(days=2), ZU + pd.Timedelta(days=2)
    luecke = tag(AUSBRUCH, auf2, zu2).iloc[20:]          # Eröffnung fehlt
    bars = pd.concat([tag(AUSBRUCH), luecke, tag(None, auf3, zu3)])
    trades, tage, ausgelassen = alle_trades(bars, [(AUF, ZU), (auf2, zu2), (auf3, zu3)], Regel())
    assert [t.tag for t in trades] == [AUF.normalize()]
    assert tage == [AUF.normalize(), auf3.normalize()] and ausgelassen == 1


# ---------- Kosten und Auswertung ----------

def mach_trade(rendite, tag="2026-03-02"):
    d = pd.Timestamp(tag)
    return Trade(d, d, 100.0, d, 100.0 * (1 + rendite), "Tagesende")


def test_kosten_fallen_beim_kauf_und_beim_verkauf_an():
    assert mach_trade(0.0).netto(0.0) == 0.0
    assert mach_trade(0.0).netto(0.1) == pytest.approx(0.999 / 1.001 - 1)


def test_auswertung():
    e = auswerten([mach_trade(0.10), mach_trade(-0.50), mach_trade(0.10)], tage=10, kosten_pct=0.0)
    assert (e.tage, e.trades) == (10, 3)
    assert e.treffer == pytest.approx(2 / 3)
    assert e.mittel == pytest.approx(-0.1)
    assert e.gesamt == pytest.approx(1.1 * 0.5 * 1.1 - 1)
    assert e.max_rueckgang == pytest.approx(-0.5)


def test_rueckgang_zaehlt_ab_dem_startkapital():
    assert auswerten([mach_trade(-0.2)], 1, 0.0).max_rueckgang == pytest.approx(-0.2)


def test_auswertung_ohne_trades():
    e = auswerten([], tage=5, kosten_pct=0.02)
    assert (e.trades, e.gesamt, e.mittel, e.max_rueckgang, e.t_wert) == (0, 0.0, 0.0, 0.0, 0.0)


# ---------- Urteil ----------

def ergebnis(renditen):
    return auswerten([mach_trade(r) for r in renditen], len(renditen), 0.0)


def test_urteil_verlust():
    e = ergebnis([-0.01, 0.005] * 50)
    assert "bleibt nichts übrig" in urteil(e, e, e, halten=0.1)


def test_urteil_zufall():
    e = ergebnis([-0.01, 0.0101] * 50)
    assert "Zufall" in urteil(e, e, e, halten=0.1)


def test_urteil_nur_eine_haelfte_im_plus():
    gut, schlecht = ergebnis([0.01, 0.02] * 50), ergebnis([-0.001] * 100)
    assert "Zufall" in urteil(gut, gut, schlecht, halten=0.1)


def test_urteil_bestanden_nennt_vergleich_mit_halten():
    e = ergebnis([0.01, 0.02] * 50)
    assert "besser als Kaufen & Halten" in urteil(e, e, e, halten=0.1)
    assert "weniger als Kaufen & Halten" in urteil(e, e, e, halten=99.0)


# ---------- Gegenprobe: Zufallskurse dürfen keinen Gewinn ergeben ----------

def test_zufallskurse_ergeben_keinen_vorteil():
    rng = np.random.default_rng(7)
    teile, sitzungen = [], []
    for d in pd.bdate_range("2024-01-01", periods=500):
        auf, zu = d + pd.Timedelta(hours=9.5), d + pd.Timedelta(hours=16)
        # 10 Schritte je Minute, damit Hoch und Tief zum Verlauf passen
        p = 100 * np.exp(np.cumsum(rng.normal(0, 0.0005 / 10 ** 0.5, (390, 10)).ravel())).reshape(390, 10)
        o = np.r_[100.0, p[:-1, -1]]
        teile.append(pd.DataFrame({"open": o, "high": np.maximum(o, p.max(1)), "low": np.minimum(o, p.min(1)),
                                   "close": p[:, -1]}, index=pd.date_range(auf, zu, freq="min", inclusive="left")))
        sitzungen.append((auf, zu))
    trades, tage, _ = alle_trades(pd.concat(teile), sitzungen, Regel())
    assert len(trades) > 200
    assert abs(auswerten(trades, len(tage), 0.0).t_wert) < 2.5
    assert auswerten(trades, len(tage), 0.05).mittel < auswerten(trades, len(tage), 0.0).mittel
