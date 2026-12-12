"""Backtest: Wie hätte die Strategie in der Vergangenheit abgeschnitten?"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .strategy import add_indicators

TRADING_DAYS = 252


@dataclass
class BacktestResult:
    symbol: str
    days: int
    trades: int
    strategy_return: float  # gesamt, z. B. 0.25 = +25 %
    buyhold_return: float
    strategy_cagr: float
    buyhold_cagr: float
    strategy_max_drawdown: float  # z. B. -0.18 = -18 %
    buyhold_max_drawdown: float

    def text(self) -> str:
        p = lambda x: f"{x * 100:+.1f} %"
        return (
            f"{self.symbol} ({self.days} Handelstage, {self.trades} Trades)\n"
            f"  Strategie:        gesamt {p(self.strategy_return)}, pro Jahr {p(self.strategy_cagr)}, "
            f"max. Rückgang {p(self.strategy_max_drawdown)}\n"
            f"  Kaufen & Halten:  gesamt {p(self.buyhold_return)}, pro Jahr {p(self.buyhold_cagr)}, "
            f"max. Rückgang {p(self.buyhold_max_drawdown)}"
        )


def _max_drawdown(equity: pd.Series) -> float:
    return float((equity / equity.cummax() - 1).min())


def _cagr(total_return: float, days: int) -> float:
    years = days / TRADING_DAYS
    if years <= 0 or total_return <= -1:
        return -1.0 if total_return <= -1 else 0.0
    return (1 + total_return) ** (1 / years) - 1


def run_backtest(
    symbol: str, prices: pd.Series, fast: int, slow: int, fee_pct: float = 0.0
) -> BacktestResult:
    """fee_pct: Kosten pro Kauf bzw. Verkauf in Prozent des Ordervolumens (0.25 = 0,25 %)."""
    df = add_indicators(prices, fast, slow)
    # Bewertung erst ab dem Tag, an dem der langsame Durchschnitt existiert
    df = df[df["slow"].notna()].copy()
    if len(df) < 2:
        raise ValueError(f"{symbol}: zu wenige Kursdaten für den Backtest")

    daily = df["close"].pct_change().fillna(0.0)
    # Signal vom Vortag gilt heute -> kein Blick in die Zukunft
    held = df["position"].shift(1).fillna(0)
    changes = held.diff().abs().fillna(held.iloc[0])
    fees = changes * fee_pct / 100

    strat_equity = (1 + held * daily - fees).cumprod()
    bh_equity = (1 + daily).cumprod()

    days = len(df) - 1
    s_ret = float(strat_equity.iloc[-1] - 1)
    b_ret = float(bh_equity.iloc[-1] - 1)
    return BacktestResult(
        symbol=symbol,
        days=days,
        trades=int(changes.sum()),
        strategy_return=s_ret,
        buyhold_return=b_ret,
        strategy_cagr=_cagr(s_ret, days),
        buyhold_cagr=_cagr(b_ret, days),
        strategy_max_drawdown=_max_drawdown(strat_equity),
        buyhold_max_drawdown=_max_drawdown(bh_equity),
    )
