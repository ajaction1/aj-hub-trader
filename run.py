#!/usr/bin/env python3
"""AJ Hub Trader – Startpunkt.

Befehle:
  python run.py backtest      Strategie mit historischen Kursen prüfen
  python run.py check         Täglicher Lauf: Signale prüfen, Nachricht senden,
                              ggf. mit Spielgeld handeln
  python run.py status        Aktuellen Stand aller Werte anzeigen (ohne Nachricht)
  python run.py testnachricht Testnachricht aufs Handy schicken
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from trader import notify
from trader.backtest import run_backtest
from trader.config import load_config
from trader.data import YAHOO, Kursquelle
from trader.strategy import latest_signal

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


def compute_signals(cfg, state: dict, quelle: Kursquelle):
    """Vergleicht den heutigen Stand mit dem gespeicherten.

    So geht kein Signal verloren, auch wenn der Lauf mal einen Tag ausfällt.
    Beim allerersten Lauf wird nur der Ausgangsstand gespeichert (Aktion START).
    """
    signals, errors = [], []
    for sym in cfg.watchlist:
        try:
            sig = latest_signal(sym, quelle(sym, cfg.history), cfg.fast, cfg.slow)
        except Exception as e:  # ein kaputter Wert soll nicht alles stoppen
            hinweis = quelle.hinweise.get(sym)
            errors.append(f"{sym}: {e}" + (f" ({hinweis})" if hinweis else ""))
            continue
        prev = state.get(sym, {}).get("in_market")
        if prev is None:
            sig.action = "START"
        elif prev != sig.in_market:
            sig.action = "KAUFEN" if sig.in_market else "VERKAUFEN"
        else:
            sig.action = "HALTEN"
        signals.append(sig)
    return signals, errors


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
    for sym in cfg.watchlist:
        try:
            res = run_backtest(sym, quelle(sym, cfg.history), cfg.fast, cfg.slow, cfg.fee_pct)
            hinweis = f" – {quelle.hinweise[sym]}" if sym in quelle.hinweise else ""
            print(res.text() + f"\n  Kurse: {quelle.herkunft[sym]}{hinweis}\n")
        except Exception as e:
            print(f"{sym}: Fehler – {e}\n")
    print("Hinweis: Gute Ergebnisse in der Vergangenheit garantieren keine Gewinne in der Zukunft.")
    return 0


def cmd_status(cfg) -> int:
    quelle = kursquelle(cfg)
    signals, errors = compute_signals(cfg, load_state(), quelle)
    for s in signals:
        lage = "investiert sein" if s.in_market else "draußen bleiben"
        print(f"{s.symbol:6} {s.price:10.2f}  SMA {s.fast:9.2f} / {s.slow:9.2f}  -> {lage:15}  [{s.action}]  "
              f"Kurse: {quelle.herkunft.get(s.symbol, '?')}")
        if s.symbol in quelle.hinweise:
            print(f"       Hinweis: {quelle.hinweise[s.symbol]}")
    for e in errors:
        print("Fehler:", e)
    return 0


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


def cmd_check(cfg) -> int:
    state = load_state()
    quelle = kursquelle(cfg)
    signals, errors = compute_signals(cfg, state, quelle)
    wechsel = quellen_wechsel(state, quelle)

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

    lines, trades = [], []
    for s in signals:
        if s.action in ("KAUFEN", "VERKAUFEN"):
            lines.append(("🟢 " if s.action == "KAUFEN" else "🔴 ") + s.text())
            if broker:
                try:
                    result = broker.act(s)
                    if result:
                        trades.append(result)
                except Exception as e:
                    errors.append(f"{s.symbol}: Spielgeld-Order fehlgeschlagen – {e}")
        state[s.symbol] = {"in_market": s.in_market, "date": s.date, "price": s.price,
                           "quelle": quelle.herkunft.get(s.symbol)}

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
            f"{s.symbol}: {'investiert sein' if s.in_market else 'draußen bleiben'} ({s.price:.2f})"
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
    elif cfg.daily_report:
        notify.send(cfg.ntfy_server, cfg.ntfy_topic, f"Keine neuen Signale ({now}).", priority="low")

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


def main() -> int:
    ap = argparse.ArgumentParser(description="AJ Hub Trader")
    ap.add_argument("befehl", choices=["backtest", "check", "status", "testnachricht"])
    ap.add_argument("--config", default="config.toml")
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
    if args.befehl == "testnachricht":
        ok = notify.send(cfg.ntfy_server, cfg.ntfy_topic, "Test: AJ Hub Trader kann dir Nachrichten schicken. 👍")
        print("Gesendet." if ok else "Nicht gesendet – ntfy_thema in config.toml prüfen.")
        return 0 if ok else 1
    return cmd_check(cfg)


if __name__ == "__main__":
    sys.exit(main())
