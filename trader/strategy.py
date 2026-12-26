"""Strategie: gleitende Durchschnitte (SMA-Crossover).

Regel:
- KAUFEN, wenn der schnelle Durchschnitt (z. B. 50 Tage) den langsamen
  (z. B. 200 Tage) von unten nach oben kreuzt.
- VERKAUFEN, wenn er ihn von oben nach unten kreuzt.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


def preis(x: float) -> str:
    """Zwei Nachkommastellen, bei Werten unter 1 vier (sonst stünde bei 0.031 nur 0.03)."""
    return f"{x:.4f}" if abs(x) < 1 else f"{x:.2f}"


class ZuWenigKurse(ValueError):
    """Der Wert hat noch nicht genug Handelstage für den langen Durchschnitt."""

    def __init__(self, symbol: str, vorhanden: int, noetig: int):
        super().__init__(f"{symbol}: zu wenige Kursdaten ({vorhanden} Tage, mindestens {noetig} nötig)")
        self.vorhanden, self.noetig = vorhanden, noetig


@dataclass
class Signal:
    symbol: str
    action: str  # "KAUFEN", "VERKAUFEN" oder "HALTEN"
    price: float
    date: str
    fast: float
    slow: float
    in_market: bool  # True = Strategie möchte investiert sein
    name: str = ""   # Klartext-Name, z. B. "Rheinmetall"

    @property
    def label(self) -> str:
        return f"{self.name} ({self.symbol})" if self.name else self.symbol

    def text(self) -> str:
        return (
            f"{self.action}: {self.label} zu {preis(self.price)} "
            f"(Stand {self.date}, SMA kurz {preis(self.fast)} / lang {preis(self.slow)})"
        )


def add_indicators(prices: pd.Series, fast: int, slow: int) -> pd.DataFrame:
    if fast >= slow:
        raise ValueError("fast muss kleiner als slow sein")
    df = pd.DataFrame({"close": prices.astype(float)})
    df["fast"] = df["close"].rolling(fast).mean()
    df["slow"] = df["close"].rolling(slow).mean()
    # 1 = investiert sein, 0 = nicht investiert; vor genug Daten: 0
    df["position"] = (df["fast"] > df["slow"]).astype(int)
    df.loc[df["slow"].isna(), "position"] = 0
    return df


def kurztrend(prices: pd.Series, hoch: int = 55, tief: int = 20) -> pd.Series | None:
    """Schnelle Zusatzregel: True ab einem neuen 55-Tage-Hoch, False ab einem neuen 20-Tage-Tief.

    Verglichen wird mit den Tagen davor, gleich hohe Kurse zählen nicht als neu.
    None, wenn es noch zu wenige Kurse gibt.
    """
    if len(prices) <= hoch:
        return None
    ereignis = pd.Series(float("nan"), index=prices.index)
    ereignis[prices < prices.rolling(tief).min().shift(1)] = 0.0
    ereignis[prices > prices.rolling(hoch).max().shift(1)] = 1.0
    return ereignis.ffill().fillna(0.0).astype(bool)


def latest_signal(symbol: str, prices: pd.Series, fast: int, slow: int) -> Signal:
    df = add_indicators(prices, fast, slow).dropna()
    if len(df) < 2:
        raise ZuWenigKurse(symbol, len(prices), slow + 1)
    today, yesterday = df.iloc[-1], df.iloc[-2]
    if today["position"] == 1 and yesterday["position"] == 0:
        action = "KAUFEN"
    elif today["position"] == 0 and yesterday["position"] == 1:
        action = "VERKAUFEN"
    else:
        action = "HALTEN"
    return Signal(
        symbol=symbol,
        action=action,
        price=float(today["close"]),
        date=str(pd.Timestamp(df.index[-1]).date()),
        fast=float(today["fast"]),
        slow=float(today["slow"]),
        in_market=bool(today["position"] == 1),
    )
