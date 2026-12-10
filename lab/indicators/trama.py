"""
TRAMA - Trend Regularity Adaptive Moving Average

Based on the LuxAlgo formula:
1. Calculate trend regularity as abs(close - close[length]) / sum(abs(close - close[1]), length)
2. Use trend regularity as an adaptive factor for EMA smoothing
3. TRAMA = alpha * close + (1 - alpha) * TRAMA[1]
   where alpha = abs(2 * TR - 1) and TR is the trend regularity

This implementation is from scratch based on the mathematical formula.
"""

import numpy as np
import pandas as pd


def _calculate_trend_regularity(close: pd.Series, length: int) -> pd.Series:
    """
    Calculate trend regularity (TR).
    
    TR = abs(close - close[length]) / sum(abs(close - close[1]), length)
    
    This measures how "regular" or "trendy" the price movement is.
    High TR = strong trend, Low TR = choppy/range-bound.
    """
    price_change_total = (close - close.shift(length)).abs()
    
    bar_changes = (close - close.shift(1)).abs()
    sum_bar_changes = bar_changes.rolling(window=length).sum()
    
    sum_bar_changes = sum_bar_changes.replace(0, np.nan)
    
    tr = price_change_total / sum_bar_changes
    tr = tr.clip(0, 1)
    
    return tr


def trama(close: pd.Series, length: int = 99) -> pd.Series:
    """
    Calculate TRAMA (Trend Regularity Adaptive Moving Average).
    
    Args:
        close: Series of closing prices
        length: Lookback period for trend regularity calculation (default: 99)
    
    Returns:
        Series containing TRAMA values
    
    Formula:
        1. TR = abs(close - close[length]) / sum(abs(close - close[1]), length)
        2. alpha = abs(2 * TR - 1)
        3. TRAMA = alpha * close + (1 - alpha) * TRAMA[1]
    
    The adaptive alpha means:
        - When TR ≈ 1 (strong trend): alpha ≈ 1, TRAMA follows price closely
        - When TR ≈ 0.5 (neutral): alpha ≈ 0, TRAMA barely moves
        - When TR ≈ 0 (choppy): alpha ≈ 1, TRAMA follows price closely
    """
    if len(close) < length + 1:
        return pd.Series(np.nan, index=close.index)
    
    tr = _calculate_trend_regularity(close, length)
    
    alpha = (2 * tr - 1).abs()
    
    trama_values = np.full(len(close), np.nan)
    
    first_valid_idx = length
    if first_valid_idx < len(close):
        trama_values[first_valid_idx] = close.iloc[first_valid_idx]
    
    for i in range(first_valid_idx + 1, len(close)):
        a = alpha.iloc[i]
        if np.isnan(a) or np.isnan(trama_values[i - 1]):
            trama_values[i] = close.iloc[i]
        else:
            trama_values[i] = a * close.iloc[i] + (1 - a) * trama_values[i - 1]
    
    return pd.Series(trama_values, index=close.index, name=f"TRAMA_{length}")


def pivot_high(
    high: pd.Series,
    left_bars: int = 15,
    right_bars: int = 15,
) -> pd.Series:
    """
    Identify pivot highs (local maxima).
    
    A pivot high occurs when the high is greater than all highs
    in the left_bars before and right_bars after it.
    
    Args:
        high: Series of high prices
        left_bars: Number of bars to look back
        right_bars: Number of bars to look forward
    
    Returns:
        Series with pivot high values (NaN where not a pivot)
    """
    pivots = pd.Series(np.nan, index=high.index)
    
    for i in range(left_bars, len(high) - right_bars):
        current_high = high.iloc[i]
        
        left_window = high.iloc[i - left_bars:i]
        right_window = high.iloc[i + 1:i + right_bars + 1]
        
        if (current_high > left_window.max()) and (current_high > right_window.max()):
            pivots.iloc[i] = current_high
    
    return pivots


def pivot_low(
    low: pd.Series,
    left_bars: int = 15,
    right_bars: int = 15,
) -> pd.Series:
    """
    Identify pivot lows (local minima).
    
    A pivot low occurs when the low is less than all lows
    in the left_bars before and right_bars after it.
    
    Args:
        low: Series of low prices
        left_bars: Number of bars to look back
        right_bars: Number of bars to look forward
    
    Returns:
        Series with pivot low values (NaN where not a pivot)
    """
    pivots = pd.Series(np.nan, index=low.index)
    
    for i in range(left_bars, len(low) - right_bars):
        current_low = low.iloc[i]
        
        left_window = low.iloc[i - left_bars:i]
        right_window = low.iloc[i + 1:i + right_bars + 1]
        
        if (current_low < left_window.min()) and (current_low < right_window.min()):
            pivots.iloc[i] = current_low
    
    return pivots


def find_resistance_levels(
    high: pd.Series,
    close: pd.Series,
    left_bars: int = 15,
    right_bars: int = 15,
    max_levels: int = 5,
) -> pd.Series:
    """
    Find the most recent pivot high resistance levels.
    
    Returns a Series where each row contains the nearest resistance level
    above the current close price, or NaN if none exists.
    
    Args:
        high: Series of high prices
        close: Series of close prices  
        left_bars: Pivot lookback bars
        right_bars: Pivot lookforward bars
        max_levels: Maximum number of resistance levels to track
    
    Returns:
        Series with the nearest resistance level above each bar's close
    """
    pivots = pivot_high(high, left_bars, right_bars)
    
    resistance = pd.Series(np.nan, index=close.index)
    active_levels: list[float] = []
    
    for i in range(len(close)):
        if not np.isnan(pivots.iloc[i]):
            active_levels.append(pivots.iloc[i])
            active_levels = sorted(active_levels)[-max_levels:]
        
        current_close = close.iloc[i]
        above_close = [lvl for lvl in active_levels if lvl > current_close]
        
        if above_close:
            resistance.iloc[i] = min(above_close)
    
    return resistance
