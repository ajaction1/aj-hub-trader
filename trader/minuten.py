"""Minutenkurse von Alpaca für den Daytrading-Backtest, mit Zwischenspeicher auf der Platte.

Geladen wird monatsweise und nur die reguläre Börsenzeit behalten. Fertige Monate landen
als Datei im Zwischenspeicher, damit ein zweiter Lauf schnell ist. Die Kurse sind nicht um
Splits und Dividenden bereinigt: Innerhalb eines Tages spielt das keine Rolle, und
gespeicherte Monate bleiben so dauerhaft richtig.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

NEW_YORK = "America/New_York"
SPALTEN = {"o": "open", "h": "high", "l": "low", "c": "close"}
Sitzung = tuple[pd.Timestamp, pd.Timestamp]


class MinutenDaten:
    def __init__(self, kurse, kalender, ordner: str | Path, jetzt: datetime | None = None):
        """kurse: StockHistoricalDataClient mit raw_data=True, kalender: TradingClient."""
        self.kurse, self.kalender, self.ordner = kurse, kalender, Path(ordner)
        # Gratis-Zugang: Gesamtmarkt-Kurse (SIP) nur mit 15 Minuten Verzögerung
        self.bis = pd.Timestamp(jetzt or datetime.now(timezone.utc)) - timedelta(minutes=20)

    @classmethod
    def mit_schluesseln(cls, api_key: str, api_secret: str, ordner: str | Path) -> "MinutenDaten":
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.trading.client import TradingClient

        return cls(StockHistoricalDataClient(api_key, api_secret, raw_data=True),
                   TradingClient(api_key, api_secret, paper=True), ordner)  # nur für den Börsenkalender

    def sitzungen(self, von: pd.Timestamp) -> list[Sitzung]:
        """Beginn und Ende aller abgeschlossenen Handelstage, auch der verkürzten (New Yorker Zeit)."""
        from alpaca.trading.requests import GetCalendarRequest

        bis = self.bis.tz_convert(NEW_YORK).tz_localize(None)
        tage = self.kalender.get_calendar(GetCalendarRequest(start=von.date(), end=bis.date()))
        return [(pd.Timestamp(t.open), pd.Timestamp(t.close)) for t in tage if pd.Timestamp(t.close) <= bis]

    def laden(self, symbol: str, start: datetime, melden=lambda text: None) -> tuple[pd.DataFrame, list[Sitzung]]:
        """Minutenkerzen (open, high, low, close) und Handelstage ab start."""
        von = pd.Timestamp(start).tz_localize(None).normalize()  # das Datum zählt, nicht die Uhrzeit
        monat1 = von.replace(day=1)
        sitzungen = self.sitzungen(monat1)
        teile = []
        for monat in pd.date_range(monat1, self.bis.tz_convert(NEW_YORK).tz_localize(None), freq="MS"):
            teil = self._monat(symbol, monat, sitzungen, melden)
            if not teil.empty:
                teile.append(teil)
        if not teile:
            raise LookupError(f"Alpaca kennt {symbol} nicht oder liefert keine Minutenkurse")
        bars = pd.concat(teile)
        bars = bars[bars.index >= von]
        # Handelstage vor dem ersten Kurs (Wert war noch nicht an der Börse) zählen nicht mit
        ab = bars.index[0].normalize() if len(bars) else von
        return bars, [s for s in sitzungen if s[0] >= ab]

    def _monat(self, symbol: str, monat: pd.Timestamp, sitzungen: list[Sitzung], melden) -> pd.DataFrame:
        naechster = monat + pd.offsets.MonthBegin(1)
        ende = naechster.tz_localize(NEW_YORK) - timedelta(seconds=1)
        fertig = ende < self.bis
        datei = self.ordner / f"{symbol}_{monat:%Y-%m}.csv.gz"
        if fertig and datei.exists():
            return pd.read_csv(datei, index_col=0, parse_dates=True)

        melden(f"{symbol}: lade Minutenkurse {monat:%m/%Y} ...")
        bars = self._abrufen(symbol, monat.tz_localize(NEW_YORK), ende if fertig else self.bis)
        offen = pd.Series(False, index=bars.index)
        for auf, zu in sitzungen:
            if monat <= auf < naechster:
                a, b = bars.index.searchsorted([auf, zu])
                offen.iloc[a:b] = True
        bars = bars[offen.to_numpy()]
        if fertig and not bars.empty:
            self.ordner.mkdir(parents=True, exist_ok=True)
            # Erst fertig schreiben, dann umbenennen: ein Abbruch hinterlässt keine halbe Datei
            halb = datei.with_name(datei.name + ".teil")
            bars.to_csv(halb, compression="gzip")
            os.replace(halb, datei)
        return bars

    def _abrufen(self, symbol: str, von: pd.Timestamp, bis: pd.Timestamp) -> pd.DataFrame:
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        roh = self.kurse.get_stock_bars(StockBarsRequest(
            symbol_or_symbols=symbol, timeframe=TimeFrame.Minute,
            start=von.tz_convert("UTC").to_pydatetime(), end=bis.tz_convert("UTC").to_pydatetime(),
            adjustment=Adjustment.RAW, feed=DataFeed.SIP,
        ))
        kerzen = (roh or {}).get(symbol) or []
        idx = pd.DatetimeIndex(pd.to_datetime([k["t"] for k in kerzen], utc=True)).tz_convert(NEW_YORK).tz_localize(None)
        df = pd.DataFrame({name: [float(k[kurz]) for k in kerzen] for kurz, name in SPALTEN.items()}, index=idx)
        return df[~df.index.duplicated(keep="last")].sort_index()
