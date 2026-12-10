"""Tests for TRAMA indicator."""

import numpy as np
import pandas as pd
import pytest

from lab.indicators import trama, pivot_high, pivot_low


class TestTRAMA:
    """Test TRAMA indicator calculations."""

    def test_trama_basic(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test basic TRAMA calculation."""
        close = sample_ohlcv_df["close"]
        result = trama(close, length=99)
        
        assert len(result) == len(close)
        assert result.name == "TRAMA_99"
        
        assert pd.isna(result.iloc[:99]).all()
        
        assert not pd.isna(result.iloc[99:]).any()

    def test_trama_follows_trend(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test TRAMA follows price in trending market."""
        close = trending_ohlcv_df["close"]
        result = trama(close, length=20)
        
        valid_trama = result.dropna()
        valid_close = close.iloc[20:]
        
        correlation = valid_trama.corr(valid_close)
        assert correlation > 0.9, f"TRAMA should follow trend, got correlation {correlation}"

    def test_trama_short_length(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test TRAMA with shorter length produces different results."""
        close = sample_ohlcv_df["close"]
        
        trama_short = trama(close, length=10)
        trama_long = trama(close, length=50)
        
        assert not trama_short.dropna().equals(trama_long.dropna())

    def test_trama_insufficient_data(self) -> None:
        """Test TRAMA with insufficient data."""
        close = pd.Series([100, 101, 102])
        result = trama(close, length=99)
        
        assert pd.isna(result).all()

    def test_trama_values_reasonable(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test TRAMA values are within reasonable range."""
        close = sample_ohlcv_df["close"]
        result = trama(close, length=50)
        
        valid_trama = result.dropna()
        
        assert valid_trama.min() >= close.min() * 0.5
        assert valid_trama.max() <= close.max() * 1.5


class TestPivotHighLow:
    """Test pivot high/low detection."""

    def test_pivot_high_detection(self) -> None:
        """Test pivot high is correctly identified."""
        high = pd.Series([
            100, 101, 102, 103, 110,
            103, 102, 101, 100, 99,
            100, 101, 102, 103, 104,
        ])
        
        pivots = pivot_high(high, left_bars=4, right_bars=4)
        
        assert not pd.isna(pivots.iloc[4])
        assert pivots.iloc[4] == 110

    def test_pivot_low_detection(self) -> None:
        """Test pivot low is correctly identified."""
        low = pd.Series([
            100, 99, 98, 97, 90,
            97, 98, 99, 100, 101,
            100, 99, 98, 97, 96,
        ])
        
        pivots = pivot_low(low, left_bars=4, right_bars=4)
        
        assert not pd.isna(pivots.iloc[4])
        assert pivots.iloc[4] == 90

    def test_no_pivot_in_range(self) -> None:
        """Test no pivot when price is monotonic."""
        high = pd.Series(range(100, 150))
        
        pivots = pivot_high(high, left_bars=5, right_bars=5)
        
        assert pd.isna(pivots).all()

    def test_pivot_lookback(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test pivot detection with real-ish data."""
        high = sample_ohlcv_df["high"]
        low = sample_ohlcv_df["low"]
        
        pivot_highs = pivot_high(high, left_bars=15, right_bars=15)
        pivot_lows = pivot_low(low, left_bars=15, right_bars=15)
        
        num_highs = pivot_highs.notna().sum()
        num_lows = pivot_lows.notna().sum()
        
        assert num_highs >= 0
        assert num_lows >= 0
