"""Tests für die Kursquelle: Alpaca zuerst, Yahoo als Ersatz."""
import json
import sys
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from trader.data import ALPACA, YAHOO, AlpacaDaten, Kursquelle, bars_to_series, period_start  # noqa: E402


def series(values):
    idx = pd.bdate_range("2020-01-01", periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


class FakeAlpaca:
    def __init__(self, data=None, fehler=None):
        self.data, self.fehler, self.calls = data or {}, fehler or {}, []

    def closes(self, symbol, period):
        self.calls.append(symbol)
        if symbol in self.fehler:
            raise self.fehler[symbol]
        return self.data[symbol].copy()


# ---------- Zeitspannen und Rohdaten ----------

def test_period_start():
    now = datetime(2026, 12, 9, 21, 30, tzinfo=timezone.utc)
    assert period_start("5y", now).year == 2021
    assert period_start("6mo", now) < datetime(2026, 6, 12, tzinfo=timezone.utc)
    assert period_start("ytd", now) == datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert period_start("max", now).year == 2016
    assert period_start("20y", now).year == 2016        # nicht vor Alpacas Historie
    with pytest.raises(ValueError):
        period_start("5 Jahre", now)


def test_bars_to_series_uses_new_york_dates():
    bars = [
        {"t": "2026-12-08T05:00:00Z", "c": 101.5},   # Mitternacht New York (Winterzeit)
        {"t": "2026-07-01T04:00:00Z", "c": 99.0},    # Mitternacht New York (Sommerzeit)
        {"t": "2026-12-08T05:00:00Z", "c": 102.0},   # doppelt -> letzter Wert zählt
    ]
    s = bars_to_series("SPY", bars)
    assert list(s.index) == [pd.Timestamp("2026-07-01"), pd.Timestamp("2026-12-08")]
    assert list(s) == [99.0, 102.0] and s.name == "SPY" and s.index.tz is None


def test_alpaca_request_parameters():
    pytest.importorskip("alpaca.data.requests")
    seen = {}

    class Client:
        def get_stock_bars(self, req):
            seen["req"] = req
            return {"SPY": [{"t": "2026-12-08T05:00:00Z", "c": 600.0}]}

    s = AlpacaDaten("k", "s", client=Client()).closes("SPY", "5y")
    req = seen["req"]
    assert list(s) == [600.0]
    assert str(getattr(req.feed, "value", req.feed)) == "sip"
    assert str(getattr(req.adjustment, "value", req.adjustment)) == "all"
    end = req.end if req.end.tzinfo else req.end.replace(tzinfo=timezone.utc)  # alpaca-py speichert UTC ohne tz
    assert end <= datetime.now(timezone.utc) - timedelta(minutes=15)   # Gratis-Zugang

    class Leer:
        def get_stock_bars(self, req):
            return {}

    with pytest.raises(LookupError):
        AlpacaDaten("k", "s", client=Leer()).closes("EUNL.DE", "5y")


# ---------- Auswahl und Ersatz ----------

def test_alpaca_first_then_yahoo_fallback():
    a = FakeAlpaca({"SPY": series([1, 2, 3])}, {"EUNL.DE": LookupError("unbekannt")})
    yahoo_calls = []
    q = Kursquelle("auto", alpaca=a, yahoo=lambda s, p: yahoo_calls.append(s) or series([7, 8]))

    assert list(q("SPY", "5y")) == [1, 2, 3] and q.herkunft["SPY"] == ALPACA and "SPY" not in q.hinweise
    assert list(q("EUNL.DE", "5y")) == [7, 8] and q.herkunft["EUNL.DE"] == YAHOO
    assert "unbekannt" in q.hinweise["EUNL.DE"] and yahoo_calls == ["EUNL.DE"]


def test_yahoo_mode_and_missing_keys():
    a = FakeAlpaca({"SPY": series([1, 2])})
    q = Kursquelle("yahoo", alpaca=a, yahoo=lambda s, p: series([5]))
    q("SPY", "5y")
    assert q.herkunft["SPY"] == YAHOO and a.calls == []

    q = Kursquelle("auto", "", "", yahoo=lambda s, p: series([5]))   # ohne Schlüssel -> Yahoo
    q("SPY", "5y")
    assert q.alpaca is None and q.herkunft["SPY"] == YAHOO

    with pytest.raises(ValueError):
        Kursquelle("alpaca", "", "")
    with pytest.raises(ValueError):
        Kursquelle("google")


def test_config_data_source(tmp_path):
    from trader.config import load_config

    base = '[strategie]\nwatchlist=["SPY"]\n'
    p = tmp_path / "c.toml"
    p.write_text(base)
    assert load_config(p).data_source == "auto"            # alte config.toml ohne [daten]
    p.write_text(base + '[daten]\nquelle="Yahoo"\n')
    assert load_config(p).data_source == "yahoo"
    for bad in ('[daten]\nquelle="google"\n', '[daten]\nquelle="alpaca"\n'):
        p.write_text(base + bad)
        with pytest.raises(ValueError):
            load_config(p)


# ---------- Tageslauf: Quellenwechsel wird einmal gemeldet ----------

@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        '[strategie]\nwatchlist=["AAA","BBB"]\nsma_kurz=5\nsma_lang=20\n'
        '[nachrichten]\nntfy_thema="test-thema"\n'
    )
    return tmp_path


def test_source_switch_is_reported_once(workdir, monkeypatch):
    import run

    up = series(np.linspace(100, 200, 120))
    alpaca = FakeAlpaca({"AAA": up, "BBB": up})
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("auto", alpaca=alpaca, yahoo=lambda s, p: up.copy()))
    sent = []
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    cfg = run.load_config("config.toml")

    # Alter Stand aus der Yahoo-Zeit (ohne "quelle"): Umstellung auf Alpaca meldet nichts
    (workdir / "state.json").write_text(json.dumps(
        {s: {"in_market": True, "date": "2026-12-08", "price": 1.0} for s in ("AAA", "BBB")}))
    run.cmd_check(cfg)
    assert sent == []
    assert json.loads((workdir / "state.json").read_text())["AAA"]["quelle"] == ALPACA

    # Alpaca fällt für AAA aus -> einmal melden, mit Grund
    alpaca.fehler["AAA"] = RuntimeError("503 Service Unavailable")
    run.cmd_check(cfg)
    assert len(sent) == 1
    title, msg = sent[0]
    assert title == "AJ Hub Trader: Kursquelle" and "AAA: Kurse kommen jetzt von Yahoo" in msg and "503" in msg
    assert "BBB" not in msg

    run.cmd_check(cfg)          # weiter Yahoo -> keine neue Meldung
    assert len(sent) == 1

    del alpaca.fehler["AAA"]    # Alpaca wieder da -> einmal melden
    run.cmd_check(cfg)
    assert len(sent) == 2 and "AAA: Kurse kommen wieder von Alpaca" in sent[1][1]


def test_error_message_names_both_sources(workdir, monkeypatch):
    import run

    def yahoo_kaputt(s, p):
        raise RuntimeError("Keine Kursdaten von Yahoo")

    alpaca = FakeAlpaca(fehler={"AAA": RuntimeError("unauthorized."), "BBB": RuntimeError("unauthorized.")})
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("auto", alpaca=alpaca, yahoo=yahoo_kaputt))
    sent = []
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    assert run.cmd_check(run.load_config("config.toml")) == 1
    title, msg = sent[-1]
    assert title == "AJ Hub Trader: Probleme" and "Yahoo" in msg and "Alpaca: unauthorized." in msg
