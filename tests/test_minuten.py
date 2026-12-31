"""Tests für die Minutenkurse (Laden, Zwischenspeicher) und das Backtest-Werkzeug."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

pytest.importorskip("alpaca.data.requests")

from trader.minuten import MinutenDaten  # noqa: E402
from werkzeuge.daytrading_backtest import bericht, main  # noqa: E402

JETZT = datetime(2026, 3, 11, 18, 0, tzinfo=timezone.utc)   # Mittwoch, 14:00 in New York


class FakeKalender:
    """Mo-Fr 9:30-16:00, am 27.02.2026 verkürzt bis 13:00."""

    def get_calendar(self, req):
        tage = pd.bdate_range(req.start, req.end)
        return [SimpleNamespace(date=d.date(), open=(d + pd.Timedelta(hours=9.5)).to_pydatetime(),
                                close=(d + pd.Timedelta(hours=13 if d.date() == date(2026, 2, 27) else 16)).to_pydatetime())
                for d in tage]


class FakeKurse:
    """Liefert für jeden Werktag Minuten von 9:00 bis 17:00 New Yorker Zeit, also auch außerbörsliche."""

    def __init__(self):
        self.anfragen = []

    def get_stock_bars(self, req):
        self.anfragen.append(req)
        a = pd.Timestamp(req.start).tz_localize("UTC").tz_convert("America/New_York")
        b = pd.Timestamp(req.end).tz_localize("UTC").tz_convert("America/New_York")
        bars = []
        for d in pd.bdate_range(a.tz_localize(None).normalize(), b.tz_localize(None).normalize()):
            for t in pd.date_range(d + pd.Timedelta(hours=9), d + pd.Timedelta(hours=17), freq="min", inclusive="left"):
                t = t.tz_localize("America/New_York")
                if a <= t <= b:
                    bars.append({"t": t.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "o": 100.0, "h": 100.2, "l": 99.8, "c": 100.0, "v": 5})
        return {req.symbol_or_symbols: bars}


@pytest.fixture
def daten(tmp_path):
    return MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=JETZT)


def test_nur_boersenzeit_und_nur_fertige_tage(daten):
    bars, sitzungen = daten.laden("SPY", datetime(2026, 2, 25, tzinfo=timezone.utc))
    assert sitzungen[0][0] == pd.Timestamp("2026-02-25 09:30")
    assert sitzungen[-1][1] == pd.Timestamp("2026-03-10 16:00")       # der laufende Tag fehlt
    assert bars.index.min() == pd.Timestamp("2026-02-25 09:30")
    assert bars.index.max() == pd.Timestamp("2026-03-10 15:59")
    kurz = bars[bars.index.normalize() == pd.Timestamp("2026-02-27")]
    assert kurz.index.max() == pd.Timestamp("2026-02-27 12:59")
    assert list(bars.columns) == ["open", "high", "low", "close"]


def test_sommerzeit(tmp_path):
    d = MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=datetime(2026, 3, 20, tzinfo=timezone.utc))
    bars, sitzungen = d.laden("SPY", datetime(2026, 3, 5, tzinfo=timezone.utc))
    # In den USA beginnt die Sommerzeit am 08.03.2026, die Börse öffnet trotzdem um 9:30 Ortszeit
    assert (bars.groupby(bars.index.normalize()).size() == 390).all()
    assert len(sitzungen) == bars.index.normalize().nunique()


def test_anfrage_unbereinigt_und_nicht_in_den_letzten_15_minuten(daten):
    daten.laden("SPY", datetime(2026, 3, 2, tzinfo=timezone.utc))
    req = daten.kurse.anfragen[-1]
    assert (req.adjustment.value, req.feed.value, str(req.timeframe)) == ("raw", "sip", "1Min")
    assert req.end <= datetime(2026, 3, 11, 17, 45)


def test_fertige_monate_kommen_beim_zweiten_mal_von_der_platte(tmp_path):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    erst = MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=JETZT)
    a, _ = erst.laden("SPY", start)
    assert len(erst.kurse.anfragen) == 3
    dann = MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=JETZT)
    b, _ = dann.laden("SPY", start)
    assert len(dann.kurse.anfragen) == 1                 # nur der laufende Monat
    pd.testing.assert_frame_equal(a, b, check_freq=False)


def test_angefangener_startmonat_speichert_trotzdem_den_ganzen_monat(tmp_path):
    MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=JETZT).laden(
        "SPY", datetime(2026, 2, 20, tzinfo=timezone.utc))
    d = MinutenDaten(FakeKurse(), FakeKalender(), tmp_path, jetzt=JETZT)
    bars, _ = d.laden("SPY", datetime(2026, 2, 1, tzinfo=timezone.utc))
    assert bars.index.min() == pd.Timestamp("2026-02-02 09:30")


def test_unbekannter_wert(tmp_path):
    leer = SimpleNamespace(get_stock_bars=lambda req: {})
    with pytest.raises(LookupError, match="XXXX"):
        MinutenDaten(leer, FakeKalender(), tmp_path, jetzt=JETZT).laden("XXXX", datetime(2026, 3, 2, tzinfo=timezone.utc))


# ---------- Werkzeug ----------

def test_bericht_zeigt_kosten_haelften_und_urteil(daten):
    bars, sitzungen = daten.laden("SPY", datetime(2026, 2, 2, tzinfo=timezone.utc))
    for auf, _ in sitzungen:                              # jeden Tag ein Ausbruch, der leicht verliert
        bars.loc[auf + pd.Timedelta(minutes=60), "close"] = 101.0
        bars.loc[auf + pd.Timedelta(minutes=61), "open"] = 101.0
    schluss = pd.Series([100.0, 110.0], index=[sitzungen[0][0].normalize(), sitzungen[-1][0].normalize()])
    text = bericht("SPY", bars, sitzungen, schluss, 0.02)
    for teil in ("SPY", "0,02 %", "1. Hälfte", "2. Hälfte", "Kaufen & Halten", "+10,0 %", "bleibt nichts übrig"):
        assert teil in text


def test_ohne_schluessel_klare_meldung(tmp_path, capsys):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[strategie]\nwatchlist = ["SPY"]\n', encoding="utf-8")
    assert main([str(cfg)]) == 2
    assert "api_key" in capsys.readouterr().out
