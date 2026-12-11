"""Candle cleaning for onchain pool data.

A thin DEX pool can print a single swap at an absurd price. Coingecko keeps
that swap in the candle, so one bar can close 5,000x above its neighbours
(MU/USDC on 2026-12-08) or near zero (SKHY/USDC, several bars). The next bar
returns to the old price. Left in, such a bar moves stops, fills exits at
prices no one could trade, and blows up drawdown.

`clean_bad_ticks` compares each open, high, low and close with the median
close of the surrounding bars (two before, the bar itself, two after). A price
more than `max_ratio` times above or below that median, or a price <= 0, is
replaced by the median, and high/low are rebuilt from the cleaned values.
Volume is left as is.

The median looks two bars ahead. This is a data-cleaning step done once on
stored history, not a signal input: a live run would see the bad print when it
happens. It is reported per pool so the reader can see how many bars changed.
"""

from __future__ import annotations

import pandas as pd

PRICE_FIELDS = ("open", "high", "low", "close")
DEFAULT_MAX_RATIO = 3.0
DEFAULT_WINDOW = 5


def clean_bad_ticks(
    df: pd.DataFrame,
    max_ratio: float = DEFAULT_MAX_RATIO,
    window: int = DEFAULT_WINDOW,
) -> tuple[pd.DataFrame, int]:
    """Return a cleaned copy of `df` and the number of bars that changed.

    `df` must be sorted by time and have open/high/low/close columns.
    """
    if max_ratio <= 1:
        raise ValueError("max_ratio must be greater than 1")
    if df is None or len(df) < 3:
        return df, 0

    out = df.copy()
    ref = out["close"].where(out["close"] > 0).rolling(
        window, center=True, min_periods=3
    ).median()
    known = ref.notna() & (ref > 0)

    changed = pd.Series(False, index=out.index)
    for field in PRICE_FIELDS:
        value = out[field]
        bad = known & ((value <= 0) | (value > ref * max_ratio) | (value < ref / max_ratio))
        if bad.any():
            out.loc[bad, field] = ref[bad]
            changed |= bad

    if changed.any():
        prices = out.loc[changed, list(PRICE_FIELDS)]
        out.loc[changed, "high"] = prices.max(axis=1)
        out.loc[changed, "low"] = prices.min(axis=1)

    return out, int(changed.sum())
