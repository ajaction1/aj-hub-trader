#!/usr/bin/env python3
"""AJ Hub Trader – Startpunkt.

Befehle:
  python run.py backtest      Strategie mit historischen Kursen prüfen
  python run.py check         Täglicher Lauf: Signale prüfen, Nachricht senden,
                              ggf. mit Spielgeld handeln
  python run.py status        Aktuellen Stand aller Werte anzeigen (ohne Nachricht)
  python run.py bestand       Wert und Gewinn/Verlust des eigenen Bestands anzeigen
  python run.py testnachricht Testnachricht aufs Handy schicken
  python run.py startkauf     Einmalig mit Spielgeld in alle Werte einsteigen, die
                              gerade auf "investiert" stehen (--nur-zeigen: nur anzeigen)
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from trader import notify
from trader import bestand as depot
from trader.backtest import run_backtest
from trader.config import load_config
from trader.data import YAHOO, Kursquelle
from trader.strategy import ZuWenigKurse, kurztrend, latest_signal, preis

STATE_FILE = Path("state.json")
ORDERS_KEY = "_spielgeld_orders"  # in state.json: Orders, deren Ausführung noch gemeldet wird


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def kursquelle(cfg) -> Kursquelle:
    return Kursquelle(cfg.data_source, cfg.api_key, cfg.api_secret)


def anzeige(cfg, sym: str) -> str:
    """Kürzel mit Klartext-Name, falls in [beobachten] einer steht."""
    name = cfg.watch_only.get(sym)
    return f"{name} ({sym})" if name else sym


def compute_signals(cfg, state: dict, quelle: Kursquelle, symbole: list[str] | None = None):
    """Vergleicht den heutigen Stand mit dem gespeicherten.

    So geht kein Signal verloren, auch wenn der Lauf mal einen Tag ausfällt.
    Beim allerersten Lauf wird nur der Ausgangsstand gespeichert (Aktion START).
    Ohne symbole werden alle Werte geprüft, auch die nur beobachteten.

    Rückgabe: (Signale, Fehlertexte, {Kürzel: Text} für nur beobachtete Werte mit zu kurzer Historie)
    """
    signals, errors, zu_jung = [], [], {}
    for sym in symbole if symbole is not None else [*cfg.watchlist, *cfg.watch_only]:
        try:
            sig = latest_signal(sym, quelle(sym, cfg.history), cfg.fast, cfg.slow)
        except Exception as e:  # ein kaputter Wert soll nicht alles stoppen
            if isinstance(e, ZuWenigKurse) and sym in cfg.watch_only:
                zu_jung[sym] = (f"{anzeige(cfg, sym)}: noch zu neu für Signale "
                                f"({e.vorhanden} von {e.noetig} Handelstagen)")
                continue
            hinweis = quelle.hinweise.get(sym)
            errors.append(f"{anzeige(cfg, sym)}: {e}" + (f" ({hinweis})" if hinweis else ""))
            continue
        sig.name = cfg.watch_only.get(sym, "")
        prev = state.get(sym, {}).get("in_market")
        if prev is None:
            sig.action = "START"
        elif prev != sig.in_market:
            sig.action = "KAUFEN" if sig.in_market else "VERKAUFEN"
        else:
            sig.action = "HALTEN"
        signals.append(sig)
    return signals, errors, zu_jung


def quellen_wechsel(state: dict, quelle: Kursquelle) -> list[str]:
    """Meldet einmalig, wenn ein Wert die Kursquelle wechselt (nicht jeden Tag)."""
    lines = []
    for sym, neu in quelle.herkunft.items():
        alt = state.get(sym, {}).get("quelle")
        if not alt or alt == neu:
            continue
        if neu == YAHOO:
            grund = quelle.hinweise.get(sym, "")
            lines.append(f"{sym}: Kurse kommen jetzt von Yahoo" + (f" – {grund}" if grund else ""))
        else:
            lines.append(f"{sym}: Kurse kommen wieder von {neu}")
    return lines


def cmd_backtest(cfg) -> int:
    print(f"Backtest: SMA {cfg.fast}/{cfg.slow}, Gebühr {cfg.fee_pct} % pro Trade, Zeitraum {cfg.history}\n")
    quelle = kursquelle(cfg)
    for sym in [*cfg.watchlist, *cfg.watch_only]:
        try:
            res = run_backtest(sym, quelle(sym, cfg.history), cfg.fast, cfg.slow, cfg.fee_pct)
            hinweis = f" – {quelle.hinweise[sym]}" if sym in quelle.hinweise else ""
            if sym in cfg.watch_only:
                print(f"{cfg.watch_only[sym]} (nur beobachtet)")
            print(res.text() + f"\n  Kurse: {quelle.herkunft[sym]}{hinweis}\n")
        except Exception as e:
            print(f"{sym}: Fehler – {e}\n")
    print("Hinweis: Gute Ergebnisse in der Vergangenheit garantieren keine Gewinne in der Zukunft.")
    return 0


def cmd_status(cfg) -> int:
    quelle = kursquelle(cfg)
    signals, errors, zu_jung = compute_signals(cfg, load_state(), quelle)
    for s in signals:
        lage = "investiert sein" if s.in_market else "draußen bleiben"
        print(f"{s.symbol:6} {preis(s.price):>10}  SMA {preis(s.fast):>9} / {preis(s.slow):>9}  -> {lage:15}  [{s.action}]  "
              f"Kurse: {quelle.herkunft.get(s.symbol, '?')}" + (f"  {s.name}, nur beobachtet" if s.name else ""))
        if s.symbol in quelle.hinweise:
            print(f"       Hinweis: {quelle.hinweise[s.symbol]}")
    for text in zu_jung.values():
        print(text)
    for sym, oben in kurztrends(cfg, quelle).items():
        print(f"Kurztrend {'oben ' if oben else 'unten'}  {anzeige(cfg, sym)}")
    for e in errors:
        print("Fehler:", e)
    return 0


def euro_kurse(cfg, quelle: Kursquelle) -> tuple[dict[str, float], dict[str, str]]:
    """Letzte Kurse der eigenen Bestände in Euro und, wo das nicht geht, der Grund."""
    kurse, fehlt = {}, {}

    def kurs(sym: str) -> float:
        if sym not in quelle.letzter_kurs:
            quelle(sym, "1mo")
        return quelle.letzter_kurs[sym]

    for sym in cfg.bestand:
        geld = depot.waehrung(sym)
        try:
            kurse[sym] = kurs(sym) * (1 if geld == "EUR" else kurs(f"{geld}EUR=X"))
        except Exception as e:
            fehlt[sym] = str(e)
    return kurse, fehlt


def cmd_bestand(cfg) -> int:
    """Eigener Bestand laut [beobachten], bewertet zum letzten Schlusskurs."""
    if not cfg.bestand:
        print("Kein Bestand hinterlegt (stueck und kaufkurs in [beobachten]).")
        return 0
    kurse, fehlt = euro_kurse(cfg, kursquelle(cfg))
    for sym, b in cfg.bestand.items():
        text = depot.zeile(b, kurse[sym]) if sym in kurse else f"kein Kurs – {fehlt[sym]}"
        print(f"{anzeige(cfg, sym)}: {text}")
    wert, einsatz = depot.summe(cfg.bestand, kurse)
    if einsatz:
        ohne = f" (ohne {', '.join(anzeige(cfg, sym) for sym in fehlt)})" if fehlt else ""
        print(f"Gesamt{ohne}: {depot.ergebnis(wert, einsatz)}")
    return 1 if fehlt else 0


def bestand_prozent(cfg, kurse: dict[str, float]) -> str:
    """Zeile für den Tagesbericht: nur Prozent, keine Beträge. Leer, wenn ein Kurs fehlt."""
    if not cfg.bestand or any(sym not in kurse for sym in cfg.bestand):
        return ""
    wert, einsatz = depot.summe(cfg.bestand, kurse)
    return f"\nDein Bestand: {depot.zahl((wert / einsatz - 1) * 100, '+,.1f')} % seit Kauf"


def orders_pruefen(broker, offen: list[dict], max_tage: int = 10):
    """Fragt gemerkte Spielgeld-Orders ab.

    Rückgabe: (weiter offen, Texte ausgeführter Orders, Texte für Probleme)
    """
    rest, ausgefuehrt, probleme = [], [], []
    for merk in offen:
        try:
            stand, text = broker.order_stand(merk)
        except Exception as e:
            stand, text = "offen", None
            fehler = f"{merk.get('symbol', '?')}: Stand der Spielgeld-Order nicht abrufbar – {e}"
        else:
            fehler = None
        if stand == "ausgefuehrt":
            ausgefuehrt.append(text)
        elif stand == "nicht_ausgefuehrt":
            probleme.append(text)
        else:
            alter = datetime.now() - datetime.fromisoformat(merk["aufgegeben"]).replace(tzinfo=None)
            if alter.days >= max_tage:
                probleme.append(f"{merk['symbol']}: Spielgeld-{merk['seite']} seit {alter.days} Tagen offen – "
                                f"wird nicht weiter verfolgt (sudo trader depot)")
            else:
                rest.append(merk)
                if fehler:
                    probleme.append(fehler)
    return rest, ausgefuehrt, probleme


def kurztrends(cfg, quelle: Kursquelle) -> dict[str, bool]:
    """Kurztrend je beobachtetem Wert (True = oben), soweit Kurse da sind."""
    if not cfg.kurztrend:
        return {}
    reihen = {sym: kurztrend(quelle.reihen[sym]) for sym in cfg.watch_only if sym in quelle.reihen}
    return {sym: bool(r.iloc[-1]) for sym, r in reihen.items() if r is not None}


def cmd_check(cfg) -> int:
    state = load_state()
    quelle = kursquelle(cfg)
    signals, errors, zu_jung = compute_signals(cfg, state, quelle)
    wechsel = quellen_wechsel(state, quelle)
    kurse, ohne_kurs = euro_kurse(cfg, quelle)
    # Fehlt schon der Kurs selbst, steht der Wert bereits in errors
    errors += [f"{anzeige(cfg, sym)}: Bestand nicht berechnet – {grund}"
               for sym, grund in ohne_kurs.items() if sym in quelle.letzter_kurs]

    broker = None
    if cfg.paper_enabled:
        from trader.paper import PaperBroker
        try:
            broker = PaperBroker(cfg.api_key, cfg.api_secret, cfg.max_order_usd, cfg.max_positions)
        except Exception as e:
            errors.append(f"Spielgeld-Konto nicht erreichbar: {e}")

    # Was ist aus den Spielgeld-Orders der letzten Läufe geworden?
    offen = state.get(ORDERS_KEY, [])
    ausgefuehrt = []
    if broker and offen:
        offen, ausgefuehrt, probleme = orders_pruefen(broker, offen)
        errors.extend(probleme)

    trends, hinweise = kurztrends(cfg, quelle), []
    for sym, oben in trends.items():
        if state.get(sym, {}).get("kurztrend", oben) != oben:
            text = ("🔼 {}: Kurztrend dreht nach oben (höchster Schlusskurs seit 55 Handelstagen, {})" if oben
                    else "🔽 {}: Kurztrend dreht nach unten (tiefster Schlusskurs seit 20 Handelstagen, {})")
            hinweise.append(text.format(anzeige(cfg, sym), preis(quelle.letzter_kurs[sym])))
            if sym in kurse:
                hinweise[-1] += f"\nDein Bestand: {depot.zeile(cfg.bestand[sym], kurse[sym])}"

    def mit_trend(sym: str) -> str:
        return f", Kurztrend {'oben' if trends[sym] else 'unten'}" if sym in trends else ""

    # Nur beobachtete Werte, die seit dem letzten Lauf dazugekommen sind (oder jetzt genug Kurse haben)
    neu = [f"{s.label}: {'investiert sein' if s.in_market else 'draußen bleiben'} ({preis(s.price)}){mit_trend(s.symbol)}"
           for s in signals if s.symbol in cfg.watch_only and s.action == "START"]
    neu += [text + mit_trend(sym) for sym, text in zu_jung.items() if sym not in state]
    for sym in zu_jung:
        state.setdefault(sym, {"zu_jung": True})

    lines, trades = [], []
    for s in signals:
        if s.action in ("KAUFEN", "VERKAUFEN"):
            lines.append(("🟢 " if s.action == "KAUFEN" else "🔴 ") + s.text())
            if s.symbol in kurse:
                lines[-1] += f"\nDein Bestand: {depot.zeile(cfg.bestand[s.symbol], kurse[s.symbol])}"
            if broker and s.symbol not in cfg.watch_only:
                try:
                    result = broker.act(s)
                    if result:
                        trades.append(result)
                except Exception as e:
                    errors.append(f"{s.symbol}: Spielgeld-Order fehlgeschlagen – {e}")
        state[s.symbol] = {"in_market": s.in_market, "date": s.date, "price": s.price,
                           "quelle": quelle.herkunft.get(s.symbol)}
    for sym, oben in trends.items():
        state[sym]["kurztrend"] = oben

    if broker:
        offen = offen + broker.neue_orders
    if offen:
        state[ORDERS_KEY] = offen
    else:
        state.pop(ORDERS_KEY, None)

    first_run = signals and all(s.action == "START" for s in signals)
    now = datetime.now().strftime("%d.%m.%Y %H:%M")

    if first_run:
        stand = "\n".join(
            f"{s.label}: {'investiert sein' if s.in_market else 'draußen bleiben'} ({preis(s.price)})"
            for s in signals
        )
        msg = f"AJ Hub Trader ist eingerichtet ({now}).\nAusgangsstand:\n{stand}\n\nAb jetzt melde ich mich bei neuen Signalen."
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, msg, title="AJ Hub Trader gestartet")
    elif lines:
        msg = "\n".join(lines)
        if trades:
            msg += "\n\nSpielgeld:\n" + "\n".join(trades)
        msg += "\n\nHinweis: Automatisches Signal, keine Anlageberatung. Echte Orders nur selbst in der ING-App."
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, msg, title=f"{len(lines)} neue(s) Signal(e)", priority="high")
    elif cfg.daily_report and not neu and not hinweise:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, f"Keine neuen Signale ({now})." + bestand_prozent(cfg, kurse),
                    priority="low")

    if hinweise and not first_run:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic,
                    "\n".join(hinweise) + "\n\nZusatz-Hinweis der schnelleren Regel, keine Anlageberatung.",
                    title="Zusatz-Hinweis: Kurztrend", tags="eyes")

    if neu and not first_run:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic,
                    "\n".join(neu) + "\n\nNur zum Beobachten, der Bot handelt diese Werte nicht.",
                    title="Neu beobachtet", tags="eyes")

    if ausgefuehrt:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, "\n".join(ausgefuehrt), title="Spielgeld: Order ausgeführt",
                    tags="moneybag")

    if wechsel:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, "\n".join(wechsel), title="AJ Hub Trader: Kursquelle",
                    tags="information_source")

    if errors:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, "\n".join(errors), title="AJ Hub Trader: Probleme", tags="warning")

    save_state(state)
    print(f"Fertig ({now}): {len(signals)} geprüft, {len(lines)} Signal(e), {len(errors)} Fehler")
    return 1 if errors and not signals else 0


def cmd_startkauf(cfg, nur_zeigen: bool = False) -> int:
    """Einmaliger Einstieg mit Spielgeld.

    Der Tageslauf kauft nur beim Wechsel von "draußen" auf "investiert". Werte, die schon
    beim Start auf "investiert" standen, bekämen so erst nach einem kompletten Auf und Ab
    eine Position. Dieser Befehl kauft sie einmal nach. Gekauft wird nur, wenn der
    gespeicherte Stand UND der heutige Stand "investiert" sagen, der Wert noch nicht im
    Depot liegt und keine Kauf-Order dafür offen ist. Mehrfaches Aufrufen kauft nichts doppelt.
    Die Ausführung meldet wie immer der nächste Tageslauf.
    """
    if not cfg.paper_enabled:
        print("Spielgeld ist aus ([spielgeld] aktiv = false). Nichts zu tun.")
        return 2
    from trader.paper import PaperBroker

    state = load_state()
    signals, errors, _ = compute_signals(cfg, state, kursquelle(cfg), cfg.watchlist)  # nur gehandelte Werte
    broker = PaperBroker(cfg.api_key, cfg.api_secret, cfg.max_order_usd, cfg.max_positions)
    held = broker.positions()
    offen = state.get(ORDERS_KEY, [])
    offene_kaeufe = {o["symbol"] for o in offen if o.get("seite") == "Kauf"}

    kandidaten, zeilen = [], []
    for s in signals:
        if not s.in_market:
            continue
        if state.get(s.symbol, {}).get("in_market") is not True:
            zeilen.append(f"{s.symbol}: übersprungen – Stand hat sich geändert, das regelt der Tageslauf")
        elif s.symbol in held:
            zeilen.append(f"{s.symbol}: schon im Depot ({held[s.symbol]:g} Stück)")
        elif s.symbol in offene_kaeufe:
            zeilen.append(f"{s.symbol}: Kauf-Order schon aufgegeben, wartet auf Ausführung")
        else:
            kandidaten.append(s)

    if nur_zeigen:
        for s in kandidaten:
            print(f"{s.symbol}: würde gekauft (bis {cfg.max_order_usd:.2f} USD, Kurs {s.price:.2f})")
        for z in zeilen + errors:
            print(z)
        if not kandidaten:
            print("Nichts zu kaufen.")
        return 0

    trades = []
    for s in kandidaten:
        kauf = replace(s, action="KAUFEN")
        try:
            result = broker.act(kauf)
            if result:
                trades.append(result)
        except Exception as e:
            errors.append(f"{s.symbol}: Spielgeld-Order fehlgeschlagen – {e}")

    if broker.neue_orders:
        state[ORDERS_KEY] = offen + broker.neue_orders
        save_state(state)

    for z in trades + zeilen + errors:
        print(z)
    if trades:
        msg = ("\n".join(trades) + "\n\nEinmaliger Einstieg in die Werte, die schon auf \"investiert\" stehen. "
               "Ausgeführt wird zur nächsten Börseneröffnung, die Ausführung melde ich beim nächsten Tageslauf.")
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, msg, title="Spielgeld: Startkauf", tags="moneybag")
    elif not errors:
        print("Nichts zu kaufen.")
    if errors and not trades:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, "\n".join(errors), title="AJ Hub Trader: Probleme", tags="warning")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="AJ Hub Trader")
    ap.add_argument("befehl", choices=["backtest", "check", "status", "bestand", "testnachricht", "startkauf"])
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--nur-zeigen", action="store_true", help="bei startkauf: nur anzeigen, nichts kaufen")
    args = ap.parse_args()
    try:
        cfg = load_config(args.config)
    except (FileNotFoundError, ValueError) as e:
        print("Einstellungsfehler:", e)
        return 2
    if args.befehl == "backtest":
        return cmd_backtest(cfg)
    if args.befehl == "status":
        return cmd_status(cfg)
    if args.befehl == "bestand":
        return cmd_bestand(cfg)
    if args.befehl == "startkauf":
        return cmd_startkauf(cfg, nur_zeigen=args.nur_zeigen)
    if args.befehl == "testnachricht":
        ok = notify.send(cfg.ntfy_server, cfg.ntfy_topic, "Test: AJ Hub Trader kann dir Nachrichten schicken. 👍")
        print("Gesendet." if ok else "Nicht gesendet – ntfy_thema in config.toml prüfen.")
        return 0 if ok else 1
    return cmd_check(cfg)


if __name__ == "__main__":
    sys.exit(main())
