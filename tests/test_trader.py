import json
import sys
import types

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

from trader.backtest import run_backtest  # noqa: E402
from trader.strategy import add_indicators, latest_signal  # noqa: E402


def series(values):
    idx = pd.bdate_range("2020-01-01", periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


def up_then_down(n_up=60, n_down=60):
    return series(list(np.linspace(100, 160, n_up)) + list(np.linspace(160, 90, n_down)))


# ---------- Strategie ----------

def test_buy_signal_on_cross_up():
    # Lange flach, dann steigend -> kurzer SMA kreuzt langen nach oben
    vals = [100.0] * 30 + [100 + i for i in range(1, 30)]
    df = add_indicators(series(vals), 5, 20)
    cross_day = df.index[(df["position"].diff() == 1)][0]
    sig = latest_signal("X", series(vals)[: df.index.get_loc(cross_day) + 1], 5, 20)
    assert sig.action == "KAUFEN" and sig.in_market


def test_sell_signal_on_cross_down():
    s = up_then_down()
    df = add_indicators(s, 5, 20)
    cross_day = df.index[(df["position"].diff() == -1)][0]
    sig = latest_signal("X", s[: df.index.get_loc(cross_day) + 1], 5, 20)
    assert sig.action == "VERKAUFEN" and not sig.in_market


def test_hold_and_too_little_data():
    s = series(np.linspace(100, 200, 50))
    assert latest_signal("X", s, 5, 20).action == "HALTEN"
    with pytest.raises(ValueError):
        latest_signal("X", s[:20], 5, 20)
    with pytest.raises(ValueError):
        add_indicators(s, 20, 5)


# ---------- Backtest ----------

def test_backtest_steady_uptrend_matches_buyhold_minus_entry_lag():
    s = series(np.linspace(100, 200, 300))
    r = run_backtest("X", s, 5, 20, fee_pct=0)
    assert r.trades == 1
    assert r.buyhold_return > 0 and r.strategy_return > 0
    assert r.strategy_return <= r.buyhold_return + 1e-9
    assert r.strategy_max_drawdown == pytest.approx(0, abs=1e-12)


def test_backtest_avoids_crash():
    s = up_then_down(120, 200)
    r = run_backtest("X", s, 5, 20, fee_pct=0)
    assert r.buyhold_return < 0
    assert r.strategy_return > r.buyhold_return
    assert r.strategy_max_drawdown > r.buyhold_max_drawdown


def test_fees_reduce_return():
    s = up_then_down(120, 200)
    assert run_backtest("X", s, 5, 20, 1.0).strategy_return < run_backtest("X", s, 5, 20, 0).strategy_return


def test_no_lookahead():
    # Sprung am letzten Tag darf der Strategie nicht zugutekommen, wenn sie am Vortag draußen war
    vals = [100.0] * 40 + [200.0]
    r = run_backtest("X", series(vals), 5, 20, 0)
    assert r.strategy_return == pytest.approx(0)


# ---------- Tageslauf (check) mit Schein-Daten ----------

@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        '[strategie]\nwatchlist=["AAA","BBB"]\nsma_kurz=5\nsma_lang=20\n'
        '[nachrichten]\nntfy_thema="test-thema"\n'
    )
    return tmp_path


def yahoo_only(monkeypatch, run, fake):
    from trader.data import Kursquelle
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("yahoo", yahoo=fake))


def test_check_flow(workdir, monkeypatch):
    import run

    prices = {"AAA": up_then_down(), "BBB": series(np.linspace(100, 200, 120))}
    sent = []
    yahoo_only(monkeypatch, run, lambda sym, period: prices[sym].copy())
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    cfg = run.load_config("config.toml")

    # Erster Lauf: nur Ausgangsstand, keine Kauf-/Verkaufssignale
    assert run.cmd_check(cfg) == 0
    assert sent[-1][0] == "AJ Hub Trader gestartet"
    state = json.loads((workdir / "state.json").read_text())
    assert state["AAA"]["in_market"] is False and state["BBB"]["in_market"] is True

    # Zweiter Lauf ohne Änderung: keine Nachricht
    n = len(sent)
    run.cmd_check(cfg)
    assert len(sent) == n

    # AAA dreht nach oben -> KAUFEN-Signal, auch wenn Tage dazwischen fehlen
    prices["AAA"] = series(list(up_then_down()) + list(np.linspace(90, 200, 40)))
    run.cmd_check(cfg)
    title, msg = sent[-1]
    assert "Signal" in title and "KAUFEN: AAA" in msg and "BBB" not in msg


def test_bad_symbol_does_not_stop_others(workdir, monkeypatch):
    import run

    def fake(sym, period):
        if sym == "AAA":
            raise RuntimeError("Keine Kursdaten")
        return series(np.linspace(100, 200, 120))

    sent = []
    yahoo_only(monkeypatch, run, fake)
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    run.cmd_check(run.load_config("config.toml"))
    assert any(t == "AJ Hub Trader: Probleme" and "AAA" in m for t, m in sent)
    assert "BBB" in json.loads((workdir / "state.json").read_text())


# ---------- Spielgeld-Broker mit Schein-Alpaca ----------

def install_fake_alpaca(monkeypatch, positions, cash=5000.0):
    orders, closed = [], []

    class Client:
        def __init__(self, key, secret, paper):
            assert paper is True
        def get_all_positions(self):
            return [types.SimpleNamespace(symbol=s, qty=q) for s, q in positions.items()]
        def get_account(self):
            return types.SimpleNamespace(cash=str(cash))
        def submit_order(self, req):
            orders.append(req)
        def close_position(self, sym):
            closed.append(sym)

    class Req:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    enums = types.SimpleNamespace(OrderSide=types.SimpleNamespace(BUY="buy"),
                                  TimeInForce=types.SimpleNamespace(DAY="day"))
    mods = {
        "alpaca": types.ModuleType("alpaca"),
        "alpaca.trading": types.ModuleType("alpaca.trading"),
        "alpaca.trading.client": types.SimpleNamespace(TradingClient=Client),
        "alpaca.trading.enums": enums,
        "alpaca.trading.requests": types.SimpleNamespace(MarketOrderRequest=Req),
    }
    for k, v in mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    return orders, closed


def sig(sym, action):
    from trader.strategy import Signal
    return Signal(sym, action, 100.0, "2026-12-09", 1, 1, action == "KAUFEN")


def test_paper_limits(monkeypatch):
    from trader.paper import PaperBroker

    orders, closed = install_fake_alpaca(monkeypatch, {"MSFT": "3"}, cash=700)
    b = PaperBroker("k", "s", max_order_usd=1000, max_positions=2)
    assert "700.00" in b.act(sig("AAPL", "KAUFEN"))      # durch Bargeld begrenzt
    assert orders[-1].notional == 700
    assert b.act(sig("MSFT", "KAUFEN")) is None           # schon im Depot
    assert "verkauft" in b.act(sig("MSFT", "VERKAUFEN"))
    assert closed == ["MSFT"]
    assert b.act(sig("TSLA", "VERKAUFEN")) is None        # nichts zu verkaufen

    orders, _ = install_fake_alpaca(monkeypatch, {"A": "1", "B": "1"})
    b = PaperBroker("k", "s", 1000, 2)
    assert "übersprungen" in b.act(sig("C", "KAUFEN")) and not orders
