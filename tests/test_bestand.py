"""Tests: eigener Bestand (Stückzahl und Kaufkurs) zu nur beobachteten Werten."""
import pytest

from test_beobachten import CONFIG, FAELLT, STEIGT, FakeBroker, bot, run, series  # noqa: F401

BESTAND = (
    '[beobachten]\n'
    '"RHM.DE" = { name = "Rheinmetall", stueck = 2.5, kaufkurs = 80 }\n'
    '"NEU.DE" = { name = "Junger ETF", stueck = 10, kaufkurs = 20 }\n'
    '"OHNE.DE" = "Ohne Bestand"\n'
)


@pytest.fixture
def depot(bot):  # noqa: F811
    bot.prices["NEU.DE"] = series([18.0] * 10)      # zu jung für Signale, Bestand zählt trotzdem
    bot.prices["OHNE.DE"] = series(STEIGT)
    bot.cfg = bot.config(CONFIG.replace('ntfy_thema="t"\n', 'ntfy_thema="t"\ntagesbericht=true\n') + BESTAND)
    return bot


def test_config_reads_holdings(depot):
    assert depot.cfg.watch_only["RHM.DE"] == "Rheinmetall"
    assert depot.cfg.watch_only["OHNE.DE"] == "Ohne Bestand"
    b = depot.cfg.bestand["RHM.DE"]
    assert (b.stueck, b.kaufkurs) == (2.5, 80)
    assert set(depot.cfg.bestand) == {"RHM.DE", "NEU.DE"}


@pytest.mark.parametrize("eintrag, grund", [
    ('"RHM.DE" = { name = "R", stueck = 2 }', "RHM.DE"),                   # Kaufkurs fehlt
    ('"RHM.DE" = { name = "R", stueck = 0, kaufkurs = 5 }', "RHM.DE"),
    ('"ABC.XX" = { name = "A", stueck = 2, kaufkurs = 5 }', "Währung"),    # Börse unbekannt
])
def test_config_rejects_bad_holdings(bot, eintrag, grund):  # noqa: F811
    with pytest.raises(ValueError, match=grund):
        bot.config(CONFIG + "[beobachten]\n" + eintrag + "\n")


def test_bestand_command_shows_values_and_total(depot, capsys):
    assert run.cmd_bestand(depot.cfg) == 0
    out = capsys.readouterr().out
    # Rheinmetall: 2,5 x 100 = 250 (gekauft für 200); ETF: 10 x 18 = 180 (gekauft für 200)
    assert "Rheinmetall (RHM.DE): 2,5 Stück, Wert 250,00 €, +50,00 € (+25,0 %)" in out
    assert "Junger ETF (NEU.DE): 10 Stück, Wert 180,00 €, -20,00 € (-10,0 %)" in out
    assert "Gesamt: Wert 430,00 €, +30,00 € (+7,5 %)" in out
    assert "Ohne Bestand" not in out


def test_bestand_command_names_missing_prices(depot, capsys):
    del depot.prices["NEU.DE"]
    assert run.cmd_bestand(depot.cfg) == 1
    out = capsys.readouterr().out
    assert "Junger ETF (NEU.DE): kein Kurs" in out
    assert "Gesamt (ohne Junger ETF (NEU.DE)): Wert 250,00 €" in out


def test_signal_message_names_own_holding(depot):
    depot.check(depot.cfg)
    depot.prices["RHM.DE"] = series(FAELLT + STEIGT)
    depot.check(depot.cfg)
    msg = depot.sent[0][1]
    assert "KAUFEN: Rheinmetall (RHM.DE)" in msg
    assert "Dein Bestand: 2,5 Stück, Wert 400,00 €, +200,00 € (+100,0 %)" in msg
    assert FakeBroker.gehandelt == []


def test_daily_report_shows_only_percent(depot):
    depot.check(depot.cfg)
    depot.check(depot.cfg)
    (_, msg), = depot.sent
    assert "Keine neuen Signale" in msg and "Dein Bestand: +7,5 % seit Kauf" in msg
    assert "€" not in msg


def test_daily_report_without_holdings_is_unchanged(bot):  # noqa: F811
    cfg = bot.config(CONFIG.replace('ntfy_thema="t"\n', 'ntfy_thema="t"\ntagesbericht=true\n'))
    bot.check(cfg)
    bot.check(cfg)
    (_, msg), = bot.sent
    assert "Keine neuen Signale" in msg and "Bestand" not in msg


# --- Werte, deren Kurs nicht in Euro kommt (Kaufkurs steht immer in Euro) ---

FREMD = ('[beobachten]\n"RDW" = { name = "Redwire", stueck = 10, kaufkurs = 4 }\n'
         '"AT4.AX" = { name = "Tungsten", stueck = 1000, kaufkurs = 0.02 }\n')


@pytest.fixture
def fremd(bot):  # noqa: F811
    bot.prices["RDW"] = series(FAELLT)                       # zuletzt 100 USD
    bot.prices["AT4.AX"] = series([0.031] * 60)
    bot.prices["USDEUR=X"] = series([0.5, 0.8])
    bot.prices["AUDEUR=X"] = series([0.5, 0.6])
    bot.cfg = bot.config(CONFIG.replace('ntfy_thema="t"\n', 'ntfy_thema="t"\ntagesbericht=true\n') + FREMD)
    return bot


def test_foreign_prices_are_converted_to_euro(fremd, capsys):
    assert run.cmd_bestand(fremd.cfg) == 0
    out = capsys.readouterr().out
    assert "Redwire (RDW): 10 Stück, Wert 800,00 €, +760,00 €" in out
    assert "Tungsten (AT4.AX): 1.000 Stück, Wert 18,60 €, -1,40 € (-7,0 %)" in out


def test_signal_converts_holding_to_euro(fremd):
    fremd.check(fremd.cfg)
    fremd.prices["RDW"] = series(FAELLT + STEIGT)
    fremd.check(fremd.cfg)
    assert "Dein Bestand: 10 Stück, Wert 1.280,00 €" in fremd.sent[0][1]


def test_missing_exchange_rate_gives_no_wrong_value(fremd):
    fremd.check(fremd.cfg)
    del fremd.prices["USDEUR=X"]
    fremd.prices["RDW"] = series(FAELLT + STEIGT)
    fremd.check(fremd.cfg)
    assert "KAUFEN: Redwire (RDW)" in fremd.sent[0][1] and "Dein Bestand" not in fremd.sent[0][1]
    assert fremd.sent[-1][0] == "AJ Hub Trader: Probleme" and "Redwire (RDW)" in fremd.sent[-1][1]


def test_penny_prices_keep_enough_digits(fremd):
    fremd.check(fremd.cfg)
    assert "Tungsten (AT4.AX): draußen bleiben (0.0310)" in fremd.sent[0][1]
