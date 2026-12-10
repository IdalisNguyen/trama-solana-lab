"""Tests for core technical indicators."""

import numpy as np
import pandas as pd
import pytest
from datetime import datetime, timedelta

from lab.indicators import (
    ema,
    atr,
    vwap_rolling,
    pivot_low_fractal,
    pivot_high_fractal,
    higher_low,
    lower_high,
    vwap_reclaim,
    vwap_loss,
    range_7d,
    move_24h,
)


class TestEMA:
    """Test EMA indicator."""

    def test_ema_basic(self) -> None:
        """Test basic EMA calculation."""
        close = pd.Series([10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20])
        result = ema(close, period=5)
        
        assert len(result) == len(close)
        assert pd.isna(result.iloc[:4]).all()
        assert not pd.isna(result.iloc[4:]).any()

    def test_ema_seed_with_first_close(self) -> None:
        """Test EMA is seeded with first close, not SMA."""
        close = pd.Series([100, 110, 105, 115, 120])
        result = ema(close, period=3)
        
        k = 2.0 / (3 + 1)
        expected = 100
        expected = 110 * k + expected * (1 - k)
        expected = 105 * k + expected * (1 - k)
        
        assert pytest.approx(result.iloc[2], rel=1e-6) == expected

    def test_ema_trending(self) -> None:
        """Test EMA follows trend."""
        close = pd.Series(range(100, 150))
        result = ema(close, period=10)
        
        assert result.dropna().is_monotonic_increasing


class TestATR:
    """Test ATR indicator."""

    def test_atr_basic(self) -> None:
        """Test basic ATR calculation."""
        n = 20
        high = pd.Series([100 + i + np.random.rand() for i in range(n)])
        low = pd.Series([100 + i - np.random.rand() for i in range(n)])
        close = (high + low) / 2
        
        result = atr(high, low, close, period=14)
        
        assert len(result) == n
        assert pd.isna(result.iloc[:13]).all()
        assert not pd.isna(result.iloc[13:]).any()

    def test_atr_simple_mean_not_wilder(self) -> None:
        """Test ATR uses simple mean, not Wilder smoothing."""
        high = pd.Series([110, 111, 112, 113, 114] * 4)
        low = pd.Series([100, 101, 102, 103, 104] * 4)
        close = pd.Series([105, 106, 107, 108, 109] * 4)
        
        result = atr(high, low, close, period=5)
        
        tr_values = high - low
        expected = tr_values.iloc[15:20].mean()
        
        assert pytest.approx(result.iloc[19], rel=1e-6) == expected

    def test_atr_with_gaps(self) -> None:
        """Test ATR handles gaps correctly."""
        high = pd.Series([100, 110, 115, 112, 108, 105, 103, 101])
        low = pd.Series([95, 98, 108, 105, 102, 100, 98, 97])
        close = pd.Series([98, 105, 110, 108, 105, 102, 100, 99])
        
        result = atr(high, low, close, period=3)
        
        assert not pd.isna(result.iloc[-1])
        assert result.iloc[-1] > 0


class TestVWAP:
    """Test rolling VWAP indicator."""

    def test_vwap_basic(self) -> None:
        """Test basic VWAP calculation."""
        n = 30
        high = pd.Series([100 + i * 0.1 for i in range(n)])
        low = pd.Series([99 + i * 0.1 for i in range(n)])
        close = pd.Series([99.5 + i * 0.1 for i in range(n)])
        volume = pd.Series([1000] * n)
        
        result = vwap_rolling(high, low, close, volume, period=24)
        
        assert len(result) == n
        assert pd.isna(result.iloc[:23]).all()
        assert not pd.isna(result.iloc[23:]).any()

    def test_vwap_weighted_average(self) -> None:
        """Test VWAP is properly volume-weighted."""
        high = pd.Series([110, 120, 130])
        low = pd.Series([100, 110, 120])
        close = pd.Series([105, 115, 125])
        volume = pd.Series([1000, 2000, 1000])
        
        result = vwap_rolling(high, low, close, volume, period=3)
        
        hlc3 = (high + low + close) / 3
        expected = (hlc3 * volume).sum() / volume.sum()
        
        assert pytest.approx(result.iloc[2], rel=1e-6) == expected

    def test_vwap_zero_volume_handling(self) -> None:
        """Test VWAP handles zero volume without division error."""
        high = pd.Series([100, 101, 102])
        low = pd.Series([99, 100, 101])
        close = pd.Series([99.5, 100.5, 101.5])
        volume = pd.Series([0, 0, 0])
        
        result = vwap_rolling(high, low, close, volume, period=3)
        
        assert not pd.isna(result.iloc[2])


class TestPivots:
    """Test pivot detection."""

    def test_pivot_low_fractal(self) -> None:
        """Test pivot low detection with strict fractal."""
        low = pd.Series([10, 9, 5, 8, 11, 12, 10, 6, 9, 12])
        
        result = pivot_low_fractal(low, left_bars=2, right_bars=2)
        
        assert not pd.isna(result.iloc[2])
        assert result.iloc[2] == 5
        
        assert not pd.isna(result.iloc[7])
        assert result.iloc[7] == 6

    def test_pivot_high_fractal(self) -> None:
        """Test pivot high detection with strict fractal."""
        high = pd.Series([10, 11, 15, 12, 9, 8, 10, 14, 11, 8])
        
        result = pivot_high_fractal(high, left_bars=2, right_bars=2)
        
        assert not pd.isna(result.iloc[2])
        assert result.iloc[2] == 15
        
        assert not pd.isna(result.iloc[7])
        assert result.iloc[7] == 14

    def test_pivot_no_equal_values(self) -> None:
        """Test strict inequality - equal values don't form pivot."""
        low = pd.Series([10, 10, 5, 5, 10])
        
        result = pivot_low_fractal(low, left_bars=2, right_bars=2)
        
        assert pd.isna(result).all()

    def test_pivot_edge_cases(self) -> None:
        """Test pivots at boundaries are excluded."""
        low = pd.Series([5, 6, 7, 8, 9])
        
        result = pivot_low_fractal(low, left_bars=2, right_bars=2)
        
        assert pd.isna(result.iloc[0])
        assert pd.isna(result.iloc[1])
        assert pd.isna(result.iloc[-1])
        assert pd.isna(result.iloc[-2])


class TestHigherLowLowerHigh:
    """Test higher low and lower high pattern detection."""

    def test_higher_low_detection(self) -> None:
        """Test higher low pattern."""
        close = pd.Series([100, 99, 95, 98, 101, 100, 97, 99, 102])
        low = pd.Series([99, 98, 94, 96, 100, 99, 96, 98, 101])
        
        pivot_lows = pivot_low_fractal(low, left_bars=2, right_bars=2)
        result = higher_low(close, pivot_lows)
        
        assert isinstance(result, pd.Series)
        assert result.dtype == bool

    def test_lower_high_detection(self) -> None:
        """Test lower high pattern."""
        close = pd.Series([100, 101, 105, 102, 99, 100, 103, 101, 98])
        high = pd.Series([101, 102, 106, 104, 100, 101, 104, 102, 99])
        
        pivot_highs = pivot_high_fractal(high, left_bars=2, right_bars=2)
        result = lower_high(close, pivot_highs)
        
        assert isinstance(result, pd.Series)
        assert result.dtype == bool

    def test_higher_low_needs_two_pivots(self) -> None:
        """Test higher low requires at least 2 pivot lows."""
        close = pd.Series([100, 99, 98, 99, 100])
        low = pd.Series([99, 98, 97, 98, 99])
        
        pivot_lows = pivot_low_fractal(low, left_bars=2, right_bars=2)
        result = higher_low(close, pivot_lows)
        
        assert (~result).all()


class TestVWAPReclaimLoss:
    """Test VWAP reclaim and loss signals."""

    def test_vwap_reclaim(self) -> None:
        """Test VWAP reclaim detection."""
        close = pd.Series([98, 99, 97, 96, 98, 101])
        vwap = pd.Series([100, 100, 100, 100, 100, 100])
        
        result = vwap_reclaim(close, vwap, lookback=4)
        
        assert result.iloc[-1] == True

    def test_vwap_reclaim_requires_prior_below(self) -> None:
        """Test VWAP reclaim requires prior close below VWAP."""
        close = pd.Series([101, 102, 103, 104, 105, 106])
        vwap = pd.Series([100, 100, 100, 100, 100, 100])
        
        result = vwap_reclaim(close, vwap, lookback=4)
        
        assert result.iloc[-1] == False

    def test_vwap_loss(self) -> None:
        """Test VWAP loss detection."""
        close = pd.Series([102, 101, 103, 104, 102, 99])
        vwap = pd.Series([100, 100, 100, 100, 100, 100])
        
        result = vwap_loss(close, vwap, lookback=4)
        
        assert result.iloc[-1] == True

    def test_vwap_loss_requires_prior_above(self) -> None:
        """Test VWAP loss requires prior close above VWAP."""
        close = pd.Series([99, 98, 97, 96, 95, 94])
        vwap = pd.Series([100, 100, 100, 100, 100, 100])
        
        result = vwap_loss(close, vwap, lookback=4)
        
        assert result.iloc[-1] == False


class TestRange7d:
    """Test 7-day high/low calculation."""

    def test_range_7d_basic(self) -> None:
        """Test 7-day range calculation."""
        n = 200
        high = pd.Series([100 + i * 0.1 + np.random.rand() for i in range(n)])
        low = pd.Series([99 + i * 0.1 - np.random.rand() for i in range(n)])
        
        hi7, lo7 = range_7d(high, low, bars=168)
        
        assert len(hi7) == n
        assert len(lo7) == n
        
        assert pd.isna(hi7.iloc[:167]).all()
        assert not pd.isna(hi7.iloc[167:]).any()

    def test_range_7d_values(self) -> None:
        """Test 7-day range values are correct."""
        high = pd.Series([100, 110, 105, 115, 108])
        low = pd.Series([95, 100, 98, 105, 102])
        
        hi7, lo7 = range_7d(high, low, bars=3)
        
        assert hi7.iloc[2] == 110
        assert lo7.iloc[2] == 95
        assert hi7.iloc[4] == 115
        assert lo7.iloc[4] == 98


class TestMove24h:
    """Test 24-hour move calculation."""

    def test_move_24h_basic(self) -> None:
        """Test 24h move calculation."""
        close_current = pd.Series([110] * 30)
        open_1h = pd.Series([100] * 30)
        
        result = move_24h(close_current, open_1h, bars=24)
        
        expected_pct = (110 - 100) / 100 * 100
        assert pytest.approx(result.iloc[24], rel=1e-6) == expected_pct

    def test_move_24h_negative(self) -> None:
        """Test 24h move with price drop."""
        close_current = pd.Series([90] * 30)
        open_1h = pd.Series([100] * 30)
        
        result = move_24h(close_current, open_1h, bars=24)
        
        expected_pct = (90 - 100) / 100 * 100
        assert pytest.approx(result.iloc[24], rel=1e-6) == expected_pct


class TestTrailingStop:
    """Test trailing stop logic used in R2 short strategy."""

    def test_trailing_stop_logic(self) -> None:
        """Test trailing stop activates at 1R and trails 1R behind."""
        entry = 100.0
        stop0 = 102.0
        risk_r = stop0 - entry
        
        trail_at_r = 1.0
        trail_gap_r = 1.0
        
        prices_low = [100, 99.5, 99.0, 98.5, 98.0, 97.0, 97.5, 98.0]
        
        st = stop0
        best = 0.0
        trailing = False
        
        for low in prices_low:
            current_r = (entry - low) / risk_r
            best = max(best, current_r)
            
            if best >= trail_at_r:
                new_stop = entry - (best - trail_gap_r) * risk_r
                if new_stop < st:
                    st = new_stop
                    trailing = True
        
        assert trailing
        
        best_low = min(prices_low)
        best_r = (entry - best_low) / risk_r
        expected_stop = entry - (best_r - trail_gap_r) * risk_r
        
        assert pytest.approx(st, rel=1e-6) == expected_stop
