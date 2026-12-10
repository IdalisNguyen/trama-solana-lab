"""Tests for trading strategies."""

from datetime import datetime

import pytest
import pandas as pd

from lab.indicators.zones import FVGZone, ZoneSide, ZoneType
from lab.strategy import BaseStrategy, EMACrossStrategy, SignalType, PositionSide
from lab.strategy.dip_desk import PendingFvg, advance_fvg_retest


class TestEMACrossStrategy:
    """Test the example EMA crossover strategy."""

    def test_strategy_name_and_params(self) -> None:
        """Test strategy metadata."""
        strategy = EMACrossStrategy(fast_period=10, slow_period=20)
        
        assert strategy.name == "ema_cross"
        assert strategy.params["fast_period"] == 10
        assert strategy.params["slow_period"] == 20

    def test_prepare_adds_indicators(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test that prepare adds required columns."""
        strategy = EMACrossStrategy()
        prepared = strategy.prepare(sample_ohlcv_df)
        
        assert "ema_fast" in prepared.columns
        assert "ema_slow" in prepared.columns
        assert "ema_fast_prev" in prepared.columns
        assert "ema_slow_prev" in prepared.columns

    def test_generate_signals_long_only(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test signal generation with longs only."""
        strategy = EMACrossStrategy(enable_shorts=False)
        prepared = strategy.prepare(trending_ohlcv_df)
        signals = strategy.generate_signals(prepared)
        
        for sig in signals:
            assert sig.side == PositionSide.LONG

    def test_generate_signals_with_shorts(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test signal generation with shorts enabled."""
        strategy = EMACrossStrategy(enable_shorts=True)
        prepared = strategy.prepare(trending_ohlcv_df)
        signals = strategy.generate_signals(prepared)
        
        entry_longs = [s for s in signals if s.signal_type == SignalType.ENTRY_LONG]
        entry_shorts = [s for s in signals if s.signal_type == SignalType.ENTRY_SHORT]
        
        assert len(entry_longs) > 0, "Should have some long entries"

    def test_signals_have_stop_loss(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test that entry signals have stop loss."""
        strategy = EMACrossStrategy(stop_loss_pct=0.02)
        prepared = strategy.prepare(sample_ohlcv_df)
        signals = strategy.generate_signals(prepared)
        
        entries = [s for s in signals if s.is_entry]
        
        for entry in entries:
            assert entry.stop_loss is not None, "Entry signals should have stop loss"

    def test_validate_dataframe_raises(self) -> None:
        """Test validation raises on missing columns."""
        strategy = EMACrossStrategy()
        
        bad_df = pd.DataFrame({"price": [100, 101, 102]})
        
        with pytest.raises(ValueError, match="missing required columns"):
            strategy.validate_dataframe(bad_df)

    def test_signal_chronological_order(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test signals are in chronological order."""
        strategy = EMACrossStrategy()
        prepared = strategy.prepare(sample_ohlcv_df)
        signals = strategy.generate_signals(prepared)
        
        if len(signals) > 1:
            for i in range(1, len(signals)):
                assert signals[i].timestamp >= signals[i - 1].timestamp


class TestBaseStrategy:
    """Test base strategy interface."""

    def test_cannot_instantiate_base(self) -> None:
        """Test BaseStrategy cannot be instantiated directly."""
        with pytest.raises(TypeError):
            BaseStrategy()


def _zone(side: ZoneSide) -> FVGZone:
    return FVGZone(100.0, 110.0, ZoneType.FVG, side, datetime(2026, 1, 1))


def test_the_first_fvg_touch_waits_for_a_retest() -> None:
    pending = PendingFvg(_zone(ZoneSide.SHORT), datetime(2026, 1, 2))

    assert advance_fvg_retest(
        pending, close=105, high=108, low=102, is_bullish=False, is_bearish=True, zone_alive=True,
    ) == "wait"
    assert pending.left is False

    assert advance_fvg_retest(
        pending, close=99, high=101, low=97, is_bullish=False, is_bearish=True, zone_alive=True,
    ) == "wait"
    assert pending.left is True

    assert advance_fvg_retest(
        pending, close=104, high=106, low=100, is_bullish=False, is_bearish=True, zone_alive=True,
    ) == "enter"


def test_a_close_through_the_fvg_cancels_the_signal() -> None:
    pending = PendingFvg(_zone(ZoneSide.SHORT), datetime(2026, 1, 2))
    pending.left = True

    assert advance_fvg_retest(
        pending, close=112, high=113, low=109, is_bullish=True, is_bearish=False, zone_alive=True,
    ) == "drop"


def test_a_dead_zone_cancels_the_pending_retest() -> None:
    pending = PendingFvg(_zone(ZoneSide.LONG), datetime(2026, 1, 2))

    assert advance_fvg_retest(
        pending, close=112, high=113, low=111, is_bullish=True, is_bearish=False, zone_alive=False,
    ) == "drop"
