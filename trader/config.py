"""Einstellungen aus config.toml laden."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .bestand import Bestand, waehrung


@dataclass
class Config:
    watchlist: list[str]
    watch_only: dict[str, str] = field(default_factory=dict)  # Kürzel -> Name, nie gehandelt
    bestand: dict[str, Bestand] = field(default_factory=dict)  # Kürzel -> eigener Bestand
    fast: int = 50
    slow: int = 200
    history: str = "5y"
    kurztrend: bool = False  # Zusatz-Hinweise für nur beobachtete Werte
    fee_pct: float = 0.25
    data_source: str = "auto"
    ntfy_topic: str = ""
    ntfy_server: str = "https://ntfy.sh"
    daily_report: bool = False
    paper_enabled: bool = False
    api_key: str = ""
    api_secret: str = ""
    max_order_usd: float = 1000.0
    max_positions: int = 5
    extra: dict = field(default_factory=dict)


def lese_beobachten(raw: dict) -> tuple[dict[str, str], dict[str, Bestand]]:
    """[beobachten]: "KÜRZEL" = "Name" oder { name = "...", stueck = 3, kaufkurs = 12.34 }."""
    namen, bestand = {}, {}
    for sym, wert in raw.items():
        sym = sym.strip().upper()
        if not isinstance(wert, dict):
            namen[sym] = str(wert).strip()
            continue
        namen[sym] = str(wert.get("name", "")).strip()
        if "stueck" not in wert and "kaufkurs" not in wert:
            continue
        b = Bestand(float(wert.get("stueck", 0)), float(wert.get("kaufkurs", 0)))
        if b.stueck <= 0 or b.kaufkurs <= 0:
            raise ValueError(f"[beobachten] {sym}: stueck und kaufkurs müssen beide größer als 0 sein.")
        if waehrung(sym) is None:
            raise ValueError(f"[beobachten] {sym}: Währung dieser Börse unbekannt, Bestand geht dafür nicht.")
        bestand[sym] = b
    return namen, bestand


def load_config(path: str | Path = "config.toml") -> Config:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"{path} fehlt. Kopiere config.example.toml nach config.toml und passe sie an."
        )
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    s = raw.get("strategie", {})
    n = raw.get("nachrichten", {})
    p = raw.get("spielgeld", {})
    d = raw.get("daten", {})
    namen, bestand = lese_beobachten(raw.get("beobachten", {}))
    cfg = Config(
        watchlist=[t.strip().upper() for t in s.get("watchlist", []) if t.strip()],
        watch_only=namen,
        bestand=bestand,
        fast=int(s.get("sma_kurz", 50)),
        slow=int(s.get("sma_lang", 200)),
        kurztrend=bool(s.get("kurztrend_hinweis", False)),
        history=str(s.get("historie", "5y")),
        fee_pct=float(s.get("gebuehr_prozent", 0.25)),
        data_source=str(d.get("quelle", "auto")).strip().lower(),
        ntfy_topic=str(n.get("ntfy_thema", "")).strip(),
        ntfy_server=str(n.get("ntfy_server", "https://ntfy.sh")).rstrip("/"),
        daily_report=bool(n.get("tagesbericht", False)),
        paper_enabled=bool(p.get("aktiv", False)),
        api_key=str(p.get("api_key", "")).strip(),
        api_secret=str(p.get("api_secret", "")).strip(),
        max_order_usd=float(p.get("max_betrag_pro_kauf", 1000.0)),
        max_positions=int(p.get("max_positionen", 5)),
    )
    if not cfg.watchlist:
        raise ValueError("Die watchlist in config.toml ist leer.")
    doppelt = [sym for sym in cfg.watch_only if sym in cfg.watchlist]
    if doppelt:
        raise ValueError(f"{', '.join(doppelt)} steht in watchlist und in [beobachten] – bitte nur einmal eintragen.")
    if cfg.fast >= cfg.slow:
        raise ValueError("sma_kurz muss kleiner als sma_lang sein.")
    if "HIER-EIGENES-THEMA" in cfg.ntfy_topic:
        cfg.ntfy_topic = ""  # Platzhalter nicht benutzen
    if cfg.data_source not in ("auto", "alpaca", "yahoo"):
        raise ValueError("quelle in [daten] muss auto, alpaca oder yahoo sein.")
    if cfg.data_source == "alpaca" and not (cfg.api_key and cfg.api_secret):
        raise ValueError("Kursquelle alpaca braucht api_key/api_secret in [spielgeld].")
    if cfg.paper_enabled and not (cfg.api_key and cfg.api_secret):
        raise ValueError("Spielgeld ist aktiv, aber api_key/api_secret fehlen.")
    return cfg
