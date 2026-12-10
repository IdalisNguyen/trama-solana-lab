"""
Core technical indicators for Dip Desk strategies.

All indicators follow the exact formulas from the strategy spec.
"""


import numpy as np
import pandas as pd


def ema(series: pd.Series, period: int) -> pd.Series:
    """
    Exponential Moving Average.

    Seeded with the first close of the series (not SMA seed).
    k = 2 / (n + 1)
    e = x * k + e_prev * (1 - k)

    Args:
        series: Price series (typically close)
        period: EMA period

    Returns:
        EMA series (NaN until period bars available)
    """
    if len(series) < period:
        return pd.Series(np.nan, index=series.index)

    k = 2.0 / (period + 1)
    result = np.full(len(series), np.nan)

    result[0] = series.iloc[0]

    for i in range(1, len(series)):
        result[i] = series.iloc[i] * k + result[i - 1] * (1 - k)

    result[:period - 1] = np.nan

    return pd.Series(result, index=series.index, name=f"EMA_{period}")


def atr(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 14,
) -> pd.Series:
    """
    Average True Range (simple mean, not Wilder smoothing).

    TR = max(high - low, |high - prev_close|, |low - prev_close|)
    ATR = simple mean of last `period` TRs

    Args:
        high: High prices
        low: Low prices
        close: Close prices
        period: ATR period (default 14)

    Returns:
        ATR series
    """
    prev_close = close.shift(1)

    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()

    true_range = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)

    atr_values = true_range.rolling(window=period).mean()

    return pd.Series(atr_values, index=close.index, name=f"ATR_{period}")


def vwap_rolling(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    volume: pd.Series,
    period: int = 24,
) -> pd.Series:
    """
    Rolling VWAP (not session-reset).

    Over the last `period` bars:
    VWAP = Σ(hlc3 * volume) / Σ(volume)
    hlc3 = (high + low + close) / 3

    If Σvolume = 0, denominator becomes 1e-12.

    Args:
        high: High prices
        low: Low prices
        close: Close prices
        volume: Volume (USD volume for DEX)
        period: Lookback period (default 24 for 24h on 1h bars)

    Returns:
        Rolling VWAP series
    """
    hlc3 = (high + low + close) / 3

    pv = hlc3 * volume

    sum_pv = pv.rolling(window=period).sum()
    sum_v = volume.rolling(window=period).sum()

    sum_v = sum_v.replace(0, 1e-12)

    vwap = sum_pv / sum_v

    return pd.Series(vwap, index=close.index, name=f"VWAP_{period}")


def pivot_low_fractal(
    low: pd.Series,
    left_bars: int = 2,
    right_bars: int = 2,
) -> pd.Series:
    """
    Strict fractal pivot low.

    Pivot low at i: low[i] < min(low[i-left..i-1], low[i+1..i+right])
    Strict inequality required on all sides.

    Args:
        low: Low prices
        left_bars: Bars to look back (default 2)
        right_bars: Bars to look forward (default 2)

    Returns:
        Series with pivot low values (NaN where not a pivot)
    """
    pivots = pd.Series(np.nan, index=low.index)

    for i in range(left_bars, len(low) - right_bars):
        current = low.iloc[i]

        left_min = low.iloc[i - left_bars:i].min()
        right_min = low.iloc[i + 1:i + right_bars + 1].min()

        if current < left_min and current < right_min:
            pivots.iloc[i] = current

    return pivots


def pivot_high_fractal(
    high: pd.Series,
    left_bars: int = 2,
    right_bars: int = 2,
) -> pd.Series:
    """
    Strict fractal pivot high.

    Pivot high at i: high[i] > max(high[i-left..i-1], high[i+1..i+right])
    Strict inequality required on all sides.

    Args:
        high: High prices
        left_bars: Bars to look back (default 2)
        right_bars: Bars to look forward (default 2)

    Returns:
        Series with pivot high values (NaN where not a pivot)
    """
    pivots = pd.Series(np.nan, index=high.index)

    for i in range(left_bars, len(high) - right_bars):
        current = high.iloc[i]

        left_max = high.iloc[i - left_bars:i].max()
        right_max = high.iloc[i + 1:i + right_bars + 1].max()

        if current > left_max and current > right_max:
            pivots.iloc[i] = current

    return pivots


def higher_low(
    close: pd.Series,
    pivot_lows: pd.Series,
    right_bars: int = 2,
) -> pd.Series:
    """
    Detect higher low pattern (vectorized O(n) implementation).

    True when:
    - At least 2 CONFIRMED pivot lows exist up to this bar
    - Latest pivot low > previous pivot low
    - Current close > latest pivot low

    A pivot at index i is confirmed only after right_bars bars have passed
    (i.e., the pivot is known at index i + right_bars).

    Args:
        close: Close prices
        pivot_lows: Series from pivot_low_fractal
        right_bars: Number of bars needed to confirm pivot (default 2)

    Returns:
        Boolean series
    """
    n = len(close)
    result = np.zeros(n, dtype=bool)

    pivot_idx = np.flatnonzero(~np.isnan(pivot_lows.values))

    if len(pivot_idx) < 2:
        return pd.Series(result, index=close.index)

    confirmed_count = np.searchsorted(
        pivot_idx, np.arange(n) - right_bars, side="right"
    )

    has_two = confirmed_count >= 2

    last_idx = np.clip(confirmed_count - 1, 0, len(pivot_idx) - 1)
    prev_idx = np.clip(confirmed_count - 2, 0, len(pivot_idx) - 1)

    pivot_values = pivot_lows.values
    last_val = np.where(has_two, pivot_values[pivot_idx[last_idx]], np.nan)
    prev_val = np.where(has_two, pivot_values[pivot_idx[prev_idx]], np.nan)

    close_vals = close.values
    result = has_two & (last_val > prev_val) & (close_vals > last_val)

    return pd.Series(result, index=close.index)


def lower_high(
    close: pd.Series,
    pivot_highs: pd.Series,
    right_bars: int = 2,
) -> pd.Series:
    """
    Detect lower high pattern (vectorized O(n) implementation).

    True when:
    - At least 2 CONFIRMED pivot highs exist up to this bar
    - Latest pivot high < previous pivot high
    - Current close < latest pivot high

    A pivot at index i is confirmed only after right_bars bars have passed
    (i.e., the pivot is known at index i + right_bars).

    Args:
        close: Close prices
        pivot_highs: Series from pivot_high_fractal
        right_bars: Number of bars needed to confirm pivot (default 2)

    Returns:
        Boolean series
    """
    n = len(close)
    result = np.zeros(n, dtype=bool)

    pivot_idx = np.flatnonzero(~np.isnan(pivot_highs.values))

    if len(pivot_idx) < 2:
        return pd.Series(result, index=close.index)

    confirmed_count = np.searchsorted(
        pivot_idx, np.arange(n) - right_bars, side="right"
    )

    has_two = confirmed_count >= 2

    last_idx = np.clip(confirmed_count - 1, 0, len(pivot_idx) - 1)
    prev_idx = np.clip(confirmed_count - 2, 0, len(pivot_idx) - 1)

    pivot_values = pivot_highs.values
    last_val = np.where(has_two, pivot_values[pivot_idx[last_idx]], np.nan)
    prev_val = np.where(has_two, pivot_values[pivot_idx[prev_idx]], np.nan)

    close_vals = close.values
    result = has_two & (last_val < prev_val) & (close_vals < last_val)

    return pd.Series(result, index=close.index)


def vwap_reclaim(
    close_15m: pd.Series,
    vwap: pd.Series,
    lookback: int = 4,
) -> pd.Series:
    """
    VWAP reclaim signal (for longs).

    True when:
    - Last closed candle close > VWAP
    - At least one of the previous 4 candle closes < VWAP

    Args:
        close_15m: 15m close prices
        vwap: VWAP values (aligned to 15m bars)
        lookback: Number of previous bars to check (default 4)

    Returns:
        Boolean series
    """
    result = pd.Series(False, index=close_15m.index)

    for i in range(lookback + 1, len(close_15m)):
        current_close = close_15m.iloc[i]
        current_vwap = vwap.iloc[i]

        if pd.isna(current_vwap):
            continue

        if current_close > current_vwap:
            prev_closes = close_15m.iloc[i - lookback:i]
            if (prev_closes < current_vwap).any():
                result.iloc[i] = True

    return result


def vwap_loss(
    close_15m: pd.Series,
    vwap: pd.Series,
    lookback: int = 4,
) -> pd.Series:
    """
    VWAP loss signal (for shorts).

    True when:
    - Last closed candle close < VWAP
    - At least one of the previous 4 candle closes > VWAP

    Args:
        close_15m: 15m close prices
        vwap: VWAP values (aligned to 15m bars)
        lookback: Number of previous bars to check (default 4)

    Returns:
        Boolean series
    """
    result = pd.Series(False, index=close_15m.index)

    for i in range(lookback + 1, len(close_15m)):
        current_close = close_15m.iloc[i]
        current_vwap = vwap.iloc[i]

        if pd.isna(current_vwap):
            continue

        if current_close < current_vwap:
            prev_closes = close_15m.iloc[i - lookback:i]
            if (prev_closes > current_vwap).any():
                result.iloc[i] = True

    return result


def range_7d(
    high_1h: pd.Series,
    low_1h: pd.Series,
    bars: int = 168,
) -> tuple[pd.Series, pd.Series]:
    """
    7-day high and low from 1h bars.

    Args:
        high_1h: 1h high prices
        low_1h: 1h low prices
        bars: Number of bars (168 = 7 days of 1h)

    Returns:
        (hi7, lo7) tuple of series
    """
    hi7 = high_1h.rolling(window=bars).max()
    lo7 = low_1h.rolling(window=bars).min()

    return hi7, lo7


def move_24h(
    close_current: pd.Series,
    open_1h: pd.Series,
    bars: int = 24,
) -> pd.Series:
    """
    24-hour price move percentage.

    mv24 = (P - open[bars ago]) / open[bars ago] * 100

    Args:
        close_current: Current close prices
        open_1h: 1h open prices
        bars: Number of bars (24 for 24h on 1h)

    Returns:
        Move percentage series
    """
    open_24h_ago = open_1h.shift(bars)

    mv24 = (close_current - open_24h_ago) / open_24h_ago * 100

    return pd.Series(mv24, name="move_24h")
