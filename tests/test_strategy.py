"""Tests for trading strategies."""

import pytest
import pandas as pd

from lab.strategy import BaseStrategy, EMACrossStrategy, SignalType, PositionSide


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
