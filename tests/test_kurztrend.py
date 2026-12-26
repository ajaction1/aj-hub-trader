"""Tests: Kurztrend (55-Tage-Hoch / 20-Tage-Tief) als Zusatz-Hinweis für beobachtete Werte."""
import pytest

from test_beobachten import BEOBACHTEN, CONFIG, FAELLT, STEIGT, FakeBroker, bot, run, series  # noqa: F401
from trader.strategy import kurztrend

AN = CONFIG.replace("sma_lang=20\n", "sma_lang=20\nkurztrend_hinweis=true\n") + BEOBACHTEN


def stand(werte):
    r = kurztrend(series(werte))
    return None if r is None else bool(r.iloc[-1])


def test_rule_needs_a_new_high_and_a_new_low():
    assert stand([100.0] * 55) is None                        # zu wenige Kurse
    assert stand([100.0] * 80) is False                       # Stillstand ist kein Ausbruch
    hoch = [100.0] * 60 + [101.0]
    assert stand(hoch) is True
    assert stand(hoch + [101.0] * 40) is True                 # Stillstand ist auch kein Rückfall
    assert stand(hoch + [100.5] * 5) is True
    assert stand(hoch + [101.0] * 25 + [100.9]) is False      # tiefster Kurs seit 20 Tagen


@pytest.fixture
def an(bot):  # noqa: F811
    bot.cfg = bot.config(AN)
    bot.prices["RHM.DE"] = series(FAELLT)
    bot.check(bot.cfg)
    bot.check(bot.cfg)
    return bot


def test_turns_are_reported_once_and_never_traded(an):
    assert an.sent == []
    an.prices["RHM.DE"] = series(FAELLT + STEIGT)
    an.check(an.cfg)
    assert [t for t, _ in an.sent] == ["1 neue(s) Signal(e)", "Zusatz-Hinweis: Kurztrend"]
    assert "Rheinmetall (RHM.DE): Kurztrend dreht nach oben" in an.sent[1][1]
    an.check(an.cfg)
    assert an.sent == []
    an.prices["RHM.DE"] = series(FAELLT + STEIGT + [130.0])
    an.check(an.cfg)
    assert "Rheinmetall (RHM.DE): Kurztrend dreht nach unten" in an.sent[-1][1]
    assert FakeBroker.gehandelt == []


def test_works_for_values_too_young_for_main_rule(bot):  # noqa: F811
    lang = AN.replace("sma_kurz=5\nsma_lang=20", "sma_kurz=50\nsma_lang=200")
    bot.prices["AAA"] = series(STEIGT * 4)
    cfg = bot.config(lang)
    bot.check(cfg)
    assert bot.state()["RHM.DE"] == {"zu_jung": True, "kurztrend": False}
    bot.prices["RHM.DE"] = series(FAELLT + STEIGT)
    bot.check(cfg)
    assert "Kurztrend dreht nach oben" in bot.sent[-1][1]


def test_state_survives_a_day_without_prices(an):
    del an.prices["RHM.DE"]
    an.check(an.cfg)
    an.prices["RHM.DE"] = series(FAELLT + STEIGT)
    an.check(an.cfg)
    assert an.sent[-1][0] == "Zusatz-Hinweis: Kurztrend"


def test_only_watched_values_and_off_by_default(bot):  # noqa: F811
    bot.check()
    bot.prices["AAA"] = series(FAELLT + STEIGT)
    bot.prices["RHM.DE"] = series(FAELLT + STEIGT)
    bot.check()
    assert all("Kurztrend" not in t + m for t, m in bot.sent)
    assert "kurztrend" not in bot.state()["RHM.DE"]
    cfg = bot.config(AN)
    bot.check(cfg)
    assert "kurztrend" not in bot.state()["AAA"] and bot.state()["RHM.DE"]["kurztrend"] is True


def test_first_announcement_names_short_trend(bot):  # noqa: F811
    bot.check(bot.config(CONFIG))
    bot.check(bot.config(AN))
    assert "Rheinmetall (RHM.DE): draußen bleiben (100.00), Kurztrend unten" in bot.sent[0][1]


def test_daily_report_is_replaced_not_doubled(an):
    cfg = an.config(AN.replace('ntfy_thema="t"\n', 'ntfy_thema="t"\ntagesbericht=true\n'))
    an.check(cfg)
    assert [m.startswith("Keine neuen Signale") for _, m in an.sent] == [True]
