"""Tests: Werte unter [beobachten] melden nur Signale und werden nie gehandelt."""
import json
import sys
import types

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1]))

import run  # noqa: E402
from trader.data import Kursquelle  # noqa: E402

STEIGT = list(np.linspace(100, 160, 60))
FAELLT = list(np.linspace(160, 100, 60))
CONFIG = (
    '[strategie]\nwatchlist=["AAA"]\nsma_kurz=5\nsma_lang=20\n'
    '[nachrichten]\nntfy_thema="t"\n'
    '[spielgeld]\naktiv=true\napi_key="PK1"\napi_secret="s"\n'
)
BEOBACHTEN = '[beobachten]\n"rhm.de" = "Rheinmetall"\n'


def series(values):
    idx = pd.bdate_range("2020-01-01", periods=len(values))
    return pd.Series(values, index=idx, dtype=float)


class FakeBroker:
    """Merkt sich, für welche Werte der Bot handeln wollte."""

    gehandelt: list[str] = []
    gekauft: dict[str, float] = {}

    def __init__(self, *args):
        self.neue_orders = []

    def positions(self):
        return dict(self.gekauft)

    def act(self, signal):
        self.gehandelt.append(signal.symbol)
        return f"{signal.symbol}: Spielgeld-Order"


@pytest.fixture
def bot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(FakeBroker, "gehandelt", [])
    monkeypatch.setattr("trader.paper.PaperBroker", FakeBroker)
    prices = {"AAA": series(STEIGT), "RHM.DE": series(FAELLT)}
    monkeypatch.setattr(run, "kursquelle", lambda cfg: Kursquelle("yahoo", yahoo=lambda s, p: prices[s].copy()))
    sent = []
    monkeypatch.setattr(run.notify, "send", lambda server, topic, msg, **kw: sent.append((kw.get("title"), msg)) or True)

    def config(text=CONFIG + BEOBACHTEN):
        (tmp_path / "config.toml").write_text(text)
        return run.load_config("config.toml")

    def check(cfg=None):
        sent.clear()
        return run.cmd_check(cfg or config())

    return types.SimpleNamespace(config=config, check=check, prices=prices, sent=sent,
                                 state=lambda: json.loads((tmp_path / "state.json").read_text()))


def test_config_reads_symbols_with_names(bot):
    assert bot.config().watch_only == {"RHM.DE": "Rheinmetall"}
    assert bot.config(CONFIG).watch_only == {}


def test_config_rejects_value_in_both_lists(bot):
    with pytest.raises(ValueError, match="AAA"):
        bot.config(CONFIG + '[beobachten]\nAAA = "Doppelt"\n')


def test_signals_are_reported_by_name_but_never_traded(bot):
    bot.check()
    bot.prices["RHM.DE"] = series(FAELLT + STEIGT)
    bot.check()
    title, msg = bot.sent[0]
    assert "Signal" in title and "KAUFEN: Rheinmetall (RHM.DE)" in msg
    bot.prices["RHM.DE"] = series(FAELLT + STEIGT + FAELLT)
    bot.check()
    assert "VERKAUFEN: Rheinmetall (RHM.DE)" in bot.sent[0][1]
    assert FakeBroker.gehandelt == []


def test_watchlist_values_are_still_traded(bot):
    bot.check()
    bot.prices["AAA"] = series(STEIGT + FAELLT)
    bot.check()
    assert FakeBroker.gehandelt == ["AAA"]


def test_startkauf_ignores_watch_only_values(bot):
    bot.prices["RHM.DE"] = series(STEIGT)
    bot.check()
    assert run.cmd_startkauf(bot.config()) == 0
    assert FakeBroker.gehandelt == ["AAA"]


def test_value_added_later_is_announced_once(bot):
    bot.check(bot.config(CONFIG))
    bot.check()
    assert [t for t, _ in bot.sent] == ["Neu beobachtet"]
    assert "Rheinmetall (RHM.DE)" in bot.sent[0][1] and "draußen bleiben" in bot.sent[0][1]
    bot.check()
    assert bot.sent == []


def test_too_young_value_is_announced_once_and_starts_later(bot):
    bot.check(bot.config(CONFIG))
    bot.prices["RHM.DE"] = series(STEIGT[:12])
    assert bot.check() == 0
    (title, msg), = bot.sent                     # keine Problem-Meldung
    assert title == "Neu beobachtet" and "Rheinmetall (RHM.DE)" in msg and "12 von 21" in msg
    bot.prices["RHM.DE"] = series(STEIGT[:13])
    bot.check()
    assert bot.sent == []                        # nicht jeden Abend wieder
    bot.prices["RHM.DE"] = series(STEIGT)
    bot.check()
    (title, msg), = bot.sent                     # jetzt reicht es: Ausgangsstand, kein Kaufsignal
    assert title == "Neu beobachtet" and "investiert sein" in msg


def test_unreachable_price_is_still_a_problem(bot):
    bot.check()
    del bot.prices["RHM.DE"]
    bot.check()
    assert bot.sent[0][0] == "AJ Hub Trader: Probleme" and "Rheinmetall (RHM.DE)" in bot.sent[0][1]
