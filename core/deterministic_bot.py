"""Decide from a snapshot of one stock and its open position."""
from dataclasses import dataclass
from math import isfinite
from statistics import mean
from typing import Literal, Sequence


@dataclass(frozen=True)
class StockState:
    closes: Sequence[float]  # Completed candles, oldest first
    invested: float = 0     # Original cost of the open position
    profit: float = 0       # Unrealized gain or loss in the same currency
    days_held: int = 0      # Calendar days


def threshold_exit(state: StockState) -> bool:
    gain = state.profit / state.invested
    return gain <= -0.05 or gain >= 0.10


def decide(state: StockState) -> Literal["BUY", "SELL", "HOLD"]:
    """Return one action without fetching prices or placing orders."""
    closes = state.closes[-21:]
    if len(closes) < 21 or any(not isfinite(p) or p <= 0 for p in closes):
        raise ValueError("Need at least 21 valid closing prices.")
    if not isfinite(state.invested) or state.invested < 0:
        raise ValueError("Invested amount must be finite and nonnegative.")
    if not isfinite(state.profit) or state.days_held < 0:
        raise ValueError("Invalid profit or holding period.")

    fast = mean(closes[-5:])
    slow = mean(closes[-20:])
    if state.invested == 0:
        if state.profit or state.days_held:
            raise ValueError("An empty position must have zero profit and days held.")
        # Scans may run less often than the candle interval. Enter while the
        # short average is above the long average instead of requiring the
        # crossover to occur on the single most recent candle.
        if fast > slow:
            return "BUY"
        return "HOLD"

    if threshold_exit(state):
        return "SELL"
    if state.days_held >= 7 and fast < slow:
        return "SELL"
    return "HOLD"


if __name__ == "__main__":
    if __package__:
        from .decision import main
    else:
        from decision import main
    main(use_llm=False)
