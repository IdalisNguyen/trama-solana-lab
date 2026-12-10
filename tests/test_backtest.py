"""Tests for the backtest engine."""

import pytest
import pandas as pd

from lab.backtest import BacktestEngine, BacktestResult
from lab.strategy import EMACrossStrategy, PositionSide


class TestBacktestEngine:
    """Test the backtest engine."""

    def test_basic_backtest(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test running a basic backtest."""
        engine = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=30.0,
            slippage_bps=30.0,
        )
        
        strategy = EMACrossStrategy()
        result = engine.run(sample_ohlcv_df, strategy)
        
        assert isinstance(result, BacktestResult)
        assert result.initial_capital == 1000.0
        assert result.strategy_name == "ema_cross"
        assert result.num_trades >= 0

    def test_backtest_with_costs(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test that costs reduce returns."""
        strategy = EMACrossStrategy()
        
        engine_with_costs = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=100.0,
            slippage_bps=100.0,
        )
        result_with_costs = engine_with_costs.run(trending_ohlcv_df, strategy)
        
        engine_no_costs = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=0.0,
            slippage_bps=0.0,
        )
        result_no_costs = engine_no_costs.run(trending_ohlcv_df, strategy)
        
        if result_with_costs.num_trades > 0:
            assert result_with_costs.total_return_pct <= result_no_costs.total_return_pct

    def test_per_side_stats(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test per-side statistics are computed."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy(enable_shorts=True)
        
        result = engine.run(trending_ohlcv_df, strategy)
        
        assert result.long_stats is not None
        assert result.short_stats is not None
        
        total_trades = result.long_stats.num_trades + result.short_stats.num_trades
        assert total_trades == result.num_trades

    def test_equity_curve(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test equity curve is generated."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(sample_ohlcv_df, strategy)
        
        assert result.equity_curve is not None
        assert len(result.equity_curve) > 0
        assert result.equity_curve.iloc[0] == 1000.0

    def test_max_drawdown(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test max drawdown calculation."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(trending_ohlcv_df, strategy)
        
        assert result.max_drawdown_pct >= 0.0
        assert result.max_drawdown_pct <= 100.0

    def test_win_rate_calculation(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test win rate is calculated correctly."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(trending_ohlcv_df, strategy)
        
        assert result.win_rate >= 0.0
        assert result.win_rate <= 100.0
        
        if result.num_trades > 0:
            winners = sum(1 for t in result.trades if t.is_winner)
            expected_win_rate = winners / result.num_trades * 100
            assert abs(result.win_rate - expected_win_rate) < 0.01

    def test_slippage_estimation(self) -> None:
        """Test dynamic slippage estimation."""
        engine = BacktestEngine(
            initial_capital=1000.0,
            slippage_bps=30.0,
            pool_liquidity_usd=1_000_000.0,
        )
        
        small_trade_slip = engine.estimate_slippage(1000.0)
        large_trade_slip = engine.estimate_slippage(100_000.0)
        
        assert large_trade_slip > small_trade_slip

    def test_no_trades_result(self) -> None:
        """Test result when no trades are made."""
        df = pd.DataFrame({
            "timestamp": pd.date_range("2026-01-01", periods=50, freq="4h"),
            "open": [100.0] * 50,
            "high": [100.1] * 50,
            "low": [99.9] * 50,
            "close": [100.0] * 50,
            "volume": [1000.0] * 50,
        })
        
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(df, strategy)
        
        assert result.num_trades == 0
        assert result.total_return_pct == 0.0
        assert result.final_capital == 1000.0

    def test_result_summary(self, sample_ohlcv_df: pd.DataFrame) -> None:
        """Test result summary dict."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(sample_ohlcv_df, strategy)
        summary = result.summary()
        
        assert "strategy" in summary
        assert "total_return_pct" in summary
        assert "long_trades" in summary
        assert "short_trades" in summary


class TestTradeResult:
    """Test trade result calculations."""

    def test_winner_detection(self, trending_ohlcv_df: pd.DataFrame) -> None:
        """Test winner/loser detection."""
        engine = BacktestEngine(initial_capital=1000.0)
        strategy = EMACrossStrategy()
        
        result = engine.run(trending_ohlcv_df, strategy)
        
        for trade in result.trades:
            if trade.pnl and trade.pnl > 0:
                assert trade.is_winner
            elif trade.pnl and trade.pnl < 0:
                assert not trade.is_winner
