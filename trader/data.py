"""Tägliche Schlusskurse.

Hauptquelle ist die offizielle Marktdaten-Schnittstelle von Alpaca (gleiche Schlüssel
wie das Spielgeld-Konto, Gratis-Zugang reicht für Tageskurse). Ersatz ist Yahoo Finance
über yfinance: für Werte, die Alpaca nicht kennt (z. B. Xetra-ETFs wie EUNL.DE),
oder wenn Alpaca gerade nicht antwortet.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import pandas as pd

ALPACA = "Alpaca"
YAHOO = "Yahoo"
ALPACA_FRUEHESTENS = datetime(2016, 1, 1, tzinfo=timezone.utc)  # Historie im Gratis-Zugang


def period_start(period: str, now: datetime | None = None) -> datetime:
    """Startzeitpunkt zu einer yfinance-Zeitspanne wie "5y", "6mo", "30d", "ytd", "max"."""
    now = now or datetime.now(timezone.utc)
    p = period.strip().lower()
    if p == "max":
        return ALPACA_FRUEHESTENS
    if p == "ytd":
        return datetime(now.year, 1, 1, tzinfo=timezone.utc)
    m = re.fullmatch(r"(\d+)(y|mo|d)", p)
    if not m:
        raise ValueError(f"Unbekannte Zeitspanne „{period}“ (erlaubt z. B. 5y, 6mo, 30d, ytd, max)")
    n, unit = int(m.group(1)), m.group(2)
    days = {"y": 365.25, "mo": 30.44, "d": 1}[unit] * n
    return max(now - timedelta(days=days + 3), ALPACA_FRUEHESTENS)


def yahoo_closes(symbol: str, period: str = "5y") -> pd.Series:
    import yfinance as yf  # erst hier laden, damit Tests ohne yfinance laufen

    hist = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=True)
    if hist is None or hist.empty or "Close" not in hist:
        raise RuntimeError(f"Keine Kursdaten für {symbol} erhalten (Kürzel richtig?)")
    closes = hist["Close"].dropna()
    closes.index = pd.to_datetime(closes.index).tz_localize(None)
    closes.name = symbol
    return closes


class AlpacaDaten:
    """Tageskurse von Alpaca, bereinigt um Splits und Dividenden (wie bei Yahoo)."""

    def __init__(self, api_key: str, api_secret: str, client=None):
        if client is None:
            from alpaca.data.historical import StockHistoricalDataClient
            client = StockHistoricalDataClient(api_key, api_secret, raw_data=True)
        self.client = client

    def closes(self, symbol: str, period: str = "5y") -> pd.Series:
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        now = datetime.now(timezone.utc)
        req = StockBarsRequest(
            symbol_or_symbols=symbol,
            timeframe=TimeFrame.Day,
            start=period_start(period, now),
            # Gratis-Zugang: Gesamtmarkt-Kurse (SIP) nur mit 15 Minuten Verzögerung
            end=now - timedelta(minutes=20),
            adjustment=Adjustment.ALL,
            feed=DataFeed.SIP,
        )
        raw = self.client.get_stock_bars(req)
        bars = (raw or {}).get(symbol) or []
        if not bars:
            raise LookupError(f"Alpaca kennt {symbol} nicht oder liefert keine Kurse")
        return bars_to_series(symbol, bars)


def bars_to_series(symbol: str, bars: list[dict]) -> pd.Series:
    """Alpaca-Rohdaten [{"t": "...Z", "c": 123.4, ...}] -> Schlusskurse je Handelstag."""
    idx = pd.to_datetime([b["t"] for b in bars], utc=True)
    # Tageskerzen tragen Mitternacht New York als Zeit -> auf das Datum dort abbilden
    idx = idx.tz_convert("America/New_York").normalize().tz_localize(None)
    s = pd.Series([float(b["c"]) for b in bars], index=idx, name=symbol).dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


class Kursquelle:
    """Holt Schlusskurse: Alpaca zuerst (wenn Schlüssel da sind), sonst bzw. ersatzweise Yahoo.

    quelle = "auto"   Alpaca, wenn Schlüssel eingetragen sind, sonst Yahoo (Standard)
             "alpaca" wie auto, aber ohne Schlüssel ein Einstellungsfehler
             "yahoo"  nur Yahoo
    Nach jedem Abruf steht in .herkunft[symbol] die tatsächliche Quelle und in
    .hinweise[symbol] der Grund, falls Yahoo einspringen musste.
    """

    def __init__(self, quelle: str = "auto", api_key: str = "", api_secret: str = "",
                 alpaca: AlpacaDaten | None = None, yahoo=yahoo_closes):
        quelle = (quelle or "auto").lower()
        if quelle not in ("auto", "alpaca", "yahoo"):
            raise ValueError(f"Kursquelle „{quelle}“ unbekannt (auto, alpaca oder yahoo)")
        self.alpaca = None if quelle == "yahoo" else alpaca
        if self.alpaca is None and quelle != "yahoo" and api_key and api_secret:
            self.alpaca = AlpacaDaten(api_key, api_secret)
        if quelle == "alpaca" and self.alpaca is None:
            raise ValueError("Kursquelle alpaca braucht api_key und api_secret in [spielgeld].")
        self.yahoo = yahoo
        self.herkunft: dict[str, str] = {}
        self.hinweise: dict[str, str] = {}
        self.letzter_kurs: dict[str, float] = {}
        self.reihen: dict[str, pd.Series] = {}

    def __call__(self, symbol: str, period: str = "5y") -> pd.Series:
        s = self._holen(symbol, period)
        self.letzter_kurs[symbol] = float(s.iloc[-1])
        self.reihen[symbol] = s
        return s

    def _holen(self, symbol: str, period: str) -> pd.Series:
        self.hinweise.pop(symbol, None)
        if self.alpaca is not None:
            try:
                s = self.alpaca.closes(symbol, period)
                self.herkunft[symbol] = ALPACA
                return s
            except Exception as e:  # Ersatzquelle versuchen
                self.hinweise[symbol] = f"Alpaca: {str(e)[:150]}"
        s = self.yahoo(symbol, period)
        self.herkunft[symbol] = YAHOO
        return s


def get_closes(symbol: str, period: str = "5y") -> pd.Series:
    """Nur Yahoo (alte Schnittstelle, für eigene Skripte)."""
    return yahoo_closes(symbol, period)
