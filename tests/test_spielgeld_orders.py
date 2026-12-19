"""Tests: Ausführung von Spielgeld-Orders wird beim nächsten Lauf gemeldet."""
import json
import sys
import types
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))


def series(values):
    idx = pd.bdate_range("2020-01-01", periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


class FakeKonto:
    """Schein-Alpaca-Papierkonto mit Orders, deren Status sich von außen setzen lässt."""

    def __init__(self, cash=5000.0):
        self.cash, self.positions, self.orders, self.n = cash, {}, {}, 0

    def _neu(self, symbol, side):
        self.n += 1
        oid = f"order-{self.n}"
        self.orders[oid] = types.SimpleNamespace(id=oid, symbol=symbol, side=side, status="accepted",
                                                 filled_qty=None, filled_avg_price=None, filled_at=None)
        return self.orders[oid]

    def fuellen(self, oid, qty, price):
        o = self.orders[oid]
        o.status, o.filled_qty, o.filled_avg_price = "filled", str(qty), str(price)
        o.filled_at = datetime(2026, 12, 10, 14, 30, 5, tzinfo=timezone.utc)

    # --- Schnittstelle wie alpaca TradingClient ---
    def get_all_positions(self):
        return [types.SimpleNamespace(symbol=s, qty=q) for s, q in self.positions.items()]

    def get_account(self):
        return types.SimpleNamespace(cash=str(self.cash))

    def submit_order(self, req):
        return self._neu(req.symbol, "buy")

    def close_position(self, sym):
        return self._neu(sym, "sell")

    def get_order_by_id(self, oid):
        if oid not in self.orders:
            raise RuntimeError("order not found")
        return self.orders[oid]


@pytest.fixture
def konto(monkeypatch):
    k = FakeKonto()

    class Client:
        def __new__(cls, key, secret, paper):
            assert paper is True
            return k

    class Req:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    enums = types.SimpleNamespace(OrderSide=types.SimpleNamespace(BUY="buy"),
                                  TimeInForce=types.SimpleNamespace(DAY="day"))
    for name, mod in {
        "alpaca": types.ModuleType("alpaca"),
        "alpaca.trading": types.ModuleType("alpaca.trading"),
        "alpaca.trading.client": types.SimpleNamespace(TradingClient=Client),
        "alpaca.trading.enums": enums,
        "alpaca.trading.requests": types.SimpleNamespace(MarketOrderRequest=Req),
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return k


@pytest.fixture
def lauf(tmp_path, monkeypatch, konto):
    """Tageslauf mit Spielgeld, Schein-Kursen und mitgeschnittenen Nachrichten."""
    import run
    from trader.data import Kursquelle

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        '[strategie]\nwatchlist=["AAA"]\nsma_kurz=5\nsma_lang=20\n'
        '[nachrichten]\nntfy_thema="t"\n'
        '[spielgeld]\naktiv=true\napi_key="PK1"\napi_secret="s"\n'
    )
    prices = {"AAA": series([100.0] * 40)}
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("yahoo", yahoo=lambda s, p: prices[s].copy()))
    sent = []
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    cfg = run.load_config("config.toml")

    def state():
        return json.loads((tmp_path / "state.json").read_text())

    return types.SimpleNamespace(run=lambda: run.cmd_check(cfg), prices=prices, sent=sent, state=state, run_mod=run)


def kaufsignal(lauf):
    lauf.prices["AAA"] = series([100.0] * 40 + list(np.linspace(101, 140, 15)))


def test_buy_fill_is_reported_next_run(lauf, konto):
    lauf.run()                                  # Ausgangsstand (flach -> draußen)
    kaufsignal(lauf)
    lauf.run()                                  # KAUFEN -> Order aufgegeben
    assert "Spielgeld-Kauf für 1000.00 USD aufgegeben" in lauf.sent[-1][1]
    orders = lauf.state()[lauf.run_mod.ORDERS_KEY]
    assert [o["id"] for o in orders] == ["order-1"] and orders[0]["seite"] == "Kauf"

    n = len(lauf.sent)
    lauf.run()                                  # Order noch nicht ausgeführt -> still, bleibt gemerkt
    assert len(lauf.sent) == n and lauf.run_mod.ORDERS_KEY in lauf.state()

    konto.fuellen("order-1", 7.5, 133.2)
    lauf.run()                                  # jetzt ausgeführt -> Meldung mit Kurs und Stückzahl
    title, msg = lauf.sent[-1]
    assert title == "Spielgeld: Order ausgeführt"
    assert "AAA: Kauf ausgeführt – 7.5 Stück zu 133.20 USD = 999.00 USD (10.12. 15:30)" in msg
    assert lauf.run_mod.ORDERS_KEY not in lauf.state()

    n = len(lauf.sent)
    lauf.run()                                  # nur einmal melden
    assert len(lauf.sent) == n


def test_rejected_order_is_a_problem(lauf, konto):
    lauf.run()
    kaufsignal(lauf)
    lauf.run()
    konto.orders["order-1"].status = types.SimpleNamespace(value="rejected")   # wie ein Enum
    lauf.run()
    title, msg = lauf.sent[-1]
    assert title == "AJ Hub Trader: Probleme" and "AAA: Spielgeld-Kauf nicht ausgeführt (Status rejected)" in msg
    assert lauf.run_mod.ORDERS_KEY not in lauf.state()


def test_sell_order_is_tracked(lauf, konto):
    lauf.run()
    kaufsignal(lauf)
    lauf.run()
    konto.fuellen("order-1", 7.5, 133.2)
    konto.positions["AAA"] = "7.5"
    lauf.prices["AAA"] = series(list(lauf.prices["AAA"]) + list(np.linspace(139, 60, 25)))
    lauf.run()                                  # Kauf gemeldet + VERKAUFEN-Signal
    assert any("Kauf ausgeführt" in m for _, m in lauf.sent)
    assert "wird verkauft" in lauf.sent[-2][1] or "wird verkauft" in lauf.sent[-1][1]
    konto.fuellen("order-2", 7.5, 120.0)
    lauf.run()
    assert "AAA: Verkauf ausgeführt – 7.5 Stück zu 120.00 USD = 900.00 USD" in lauf.sent[-1][1]


def test_orders_pruefen_unreachable_and_too_old():
    import run

    class Broker:
        def order_stand(self, merk):
            raise RuntimeError("timeout")

    jetzt = datetime.now().astimezone()
    frisch = {"id": "a", "symbol": "AAA", "seite": "Kauf", "aufgegeben": jetzt.isoformat()}
    alt = {"id": "b", "symbol": "BBB", "seite": "Verkauf",
           "aufgegeben": (jetzt - timedelta(days=11)).isoformat()}
    rest, ausgefuehrt, probleme = run.orders_pruefen(Broker(), [frisch, alt])
    assert rest == [frisch] and ausgefuehrt == []
    assert any("AAA" in p and "timeout" in p for p in probleme)          # bleibt gemerkt, Problem gemeldet
    assert any("BBB" in p and "11 Tagen offen" in p for p in probleme)   # zu alt -> aufgegeben


def test_paper_off_keeps_orders(lauf, konto, monkeypatch):
    lauf.run()
    kaufsignal(lauf)
    lauf.run()
    cfg_ohne = lauf.run_mod.load_config("config.toml")
    cfg_ohne.paper_enabled = False
    lauf.run_mod.cmd_check(cfg_ohne)            # ohne Spielgeld: nichts abfragen, nichts verlieren
    assert [o["id"] for o in lauf.state()[lauf.run_mod.ORDERS_KEY]] == ["order-1"]


# --- Startkauf: einmalig in die Werte einsteigen, die schon auf "investiert" stehen ---

@pytest.fixture
def start(tmp_path, monkeypatch, konto):
    """Drei Werte: AAA und CCC steigen (investiert), BBB fällt (draußen)."""
    import run
    from trader.data import Kursquelle

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.toml").write_text(
        '[strategie]\nwatchlist=["AAA","BBB","CCC"]\nsma_kurz=5\nsma_lang=20\n'
        '[nachrichten]\nntfy_thema="t"\n'
        '[spielgeld]\naktiv=true\napi_key="PK1"\napi_secret="s"\nmax_betrag_pro_kauf=1000\n'
    )
    steigt, faellt = list(np.linspace(100, 160, 60)), list(np.linspace(160, 100, 60))
    prices = {"AAA": series(steigt), "BBB": series(faellt), "CCC": series(steigt)}
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("yahoo", yahoo=lambda s, p: prices[s].copy()))
    sent = []
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)
    cfg = run.load_config("config.toml")
    run.cmd_check(cfg)                          # Ausgangsstand merken (keine Orders)
    sent.clear()

    def state():
        return json.loads((tmp_path / "state.json").read_text())

    return types.SimpleNamespace(run_mod=run, cfg=cfg, prices=prices, sent=sent, state=state)


def test_startkauf_buys_invested_values_once(start, konto):
    assert start.run_mod.cmd_startkauf(start.cfg) == 0
    gekauft = sorted(o.symbol for o in konto.orders.values())
    assert gekauft == ["AAA", "CCC"]            # BBB steht auf draußen -> nicht kaufen
    merk = start.state()[start.run_mod.ORDERS_KEY]
    assert sorted(o["symbol"] for o in merk) == ["AAA", "CCC"] and all(o["seite"] == "Kauf" for o in merk)
    title, msg = start.sent[-1]
    assert title == "Spielgeld: Startkauf" and "AAA: Spielgeld-Kauf für 1000.00 USD aufgegeben" in msg

    # zweiter Aufruf, solange die Orders noch offen sind: nichts doppelt kaufen
    assert start.run_mod.cmd_startkauf(start.cfg) == 0
    assert len(konto.orders) == 2

    # Ausführung meldet der normale Tageslauf
    konto.fuellen("order-1", 6.25, 160.0)
    start.run_mod.cmd_check(start.cfg)
    assert any(t == "Spielgeld: Order ausgeführt" for t, _ in start.sent)


def test_startkauf_skips_held_and_dry_run(start, konto):
    konto.positions["AAA"] = "3"
    assert start.run_mod.cmd_startkauf(start.cfg, nur_zeigen=True) == 0
    assert konto.orders == {} and start.sent == []   # nur zeigen: keine Order, keine Nachricht
    assert start.run_mod.ORDERS_KEY not in start.state()
    start.run_mod.cmd_startkauf(start.cfg)
    assert [o.symbol for o in konto.orders.values()] == ["CCC"]


def test_startkauf_skips_value_whose_signal_changed(start, konto):
    # CCC ist seit dem letzten Lauf unter die Schwelle gefallen: das regelt der Tageslauf, kein Startkauf
    start.prices["CCC"] = series(list(start.prices["CCC"]) + list(np.linspace(159, 90, 25)))
    start.run_mod.cmd_startkauf(start.cfg)
    assert [o.symbol for o in konto.orders.values()] == ["AAA"]


def test_startkauf_needs_paper(start, konto):
    start.cfg.paper_enabled = False
    assert start.run_mod.cmd_startkauf(start.cfg) == 2
    assert konto.orders == {}
