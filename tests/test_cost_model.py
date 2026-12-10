"""Tests for the backtest cost model."""

import pytest
import pandas as pd
from datetime import datetime, timedelta
from decimal import Decimal

from lab.backtest import BacktestEngine
from lab.strategy.base import SignalType, TradeSignal, PositionSide


class TestCostModel:
    """Test that costs are applied correctly and symmetrically."""

    def test_round_trip_long_cost(self) -> None:
        """
        Test long round-trip: same-price entry/exit with F fee + S slippage per side
        should cost approximately 2*(F+S).
        """
        engine = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=30.0,
            slippage_bps=30.0,
            pool_liquidity_usd=None,
        )
        
        entry_price = 100.0
        exit_price = 100.0
        
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 0, 0),
                datetime(2026, 1, 1, 0, 15),
                datetime(2026, 1, 1, 0, 30),
            ],
            "open": [100.0, 100.0, 100.0],
            "high": [100.0, 100.0, 100.0],
            "low": [100.0, 100.0, 100.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        
        signals = [
            TradeSignal(
                signal_type=SignalType.ENTRY_LONG,
                timestamp=datetime(2026, 1, 1, 0, 15),
                price=Decimal(str(entry_price)),
                stop_loss=Decimal("95"),
            ),
            TradeSignal(
                signal_type=SignalType.EXIT_LONG,
                timestamp=datetime(2026, 1, 1, 0, 30),
                price=Decimal(str(exit_price)),
                exit_reason="test",
            ),
        ]
        
        result = engine._run_with_signals(df, signals, "test", {})
        
        assert result.num_trades == 1
        trade = result.trades[0]
        
        cost_per_side = (30 + 30) / 10000
        expected_cost_pct = 2 * cost_per_side * 100
        
        actual_cost_pct = -trade.pnl_pct * 100
        
        assert abs(actual_cost_pct - expected_cost_pct) < 0.1, \
            f"Long round-trip cost {actual_cost_pct:.3f}% != expected ~{expected_cost_pct:.3f}%"

    def test_round_trip_short_cost(self) -> None:
        """
        Test short round-trip: same-price entry/exit with F fee + S slippage per side
        should cost approximately 2*(F+S).
        """
        engine = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=30.0,
            slippage_bps=30.0,
            pool_liquidity_usd=None,
        )
        
        entry_price = 100.0
        exit_price = 100.0
        
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 0, 0),
                datetime(2026, 1, 1, 0, 15),
                datetime(2026, 1, 1, 0, 30),
            ],
            "open": [100.0, 100.0, 100.0],
            "high": [100.0, 100.0, 100.0],
            "low": [100.0, 100.0, 100.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        
        signals = [
            TradeSignal(
                signal_type=SignalType.ENTRY_SHORT,
                timestamp=datetime(2026, 1, 1, 0, 15),
                price=Decimal(str(entry_price)),
                stop_loss=Decimal("105"),
            ),
            TradeSignal(
                signal_type=SignalType.EXIT_SHORT,
                timestamp=datetime(2026, 1, 1, 0, 30),
                price=Decimal(str(exit_price)),
                exit_reason="test",
            ),
        ]
        
        result = engine._run_with_signals(df, signals, "test", {})
        
        assert result.num_trades == 1
        trade = result.trades[0]
        
        cost_per_side = (30 + 30) / 10000
        expected_cost_pct = 2 * cost_per_side * 100
        
        actual_cost_pct = -trade.pnl_pct * 100
        
        assert abs(actual_cost_pct - expected_cost_pct) < 0.1, \
            f"Short round-trip cost {actual_cost_pct:.3f}% != expected ~{expected_cost_pct:.3f}%"

    def test_long_short_cost_symmetry(self) -> None:
        """Test that long and short have symmetric costs."""
        engine = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=30.0,
            slippage_bps=30.0,
        )
        
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 0, 0),
                datetime(2026, 1, 1, 0, 15),
                datetime(2026, 1, 1, 0, 30),
            ],
            "open": [100.0, 100.0, 100.0],
            "high": [100.0, 100.0, 100.0],
            "low": [100.0, 100.0, 100.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        
        long_signals = [
            TradeSignal(
                signal_type=SignalType.ENTRY_LONG,
                timestamp=datetime(2026, 1, 1, 0, 15),
                price=Decimal("100"),
            ),
            TradeSignal(
                signal_type=SignalType.EXIT_LONG,
                timestamp=datetime(2026, 1, 1, 0, 30),
                price=Decimal("100"),
            ),
        ]
        
        short_signals = [
            TradeSignal(
                signal_type=SignalType.ENTRY_SHORT,
                timestamp=datetime(2026, 1, 1, 0, 15),
                price=Decimal("100"),
            ),
            TradeSignal(
                signal_type=SignalType.EXIT_SHORT,
                timestamp=datetime(2026, 1, 1, 0, 30),
                price=Decimal("100"),
            ),
        ]
        
        long_result = engine._run_with_signals(df, long_signals, "test", {})
        short_result = engine._run_with_signals(df, short_signals, "test", {})
        
        long_cost = abs(long_result.trades[0].pnl_pct)
        short_cost = abs(short_result.trades[0].pnl_pct)
        
        assert abs(long_cost - short_cost) < 0.001, \
            f"Long cost {long_cost:.4f} != Short cost {short_cost:.4f}"

    def test_no_cost_gives_zero_pnl_on_flat(self) -> None:
        """Test that zero fees/slippage gives zero PnL on flat trade."""
        engine = BacktestEngine(
            initial_capital=1000.0,
            fee_bps=0.0,
            slippage_bps=0.0,
        )
        
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 0, 0),
                datetime(2026, 1, 1, 0, 15),
                datetime(2026, 1, 1, 0, 30),
            ],
            "open": [100.0, 100.0, 100.0],
            "high": [100.0, 100.0, 100.0],
            "low": [100.0, 100.0, 100.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [1000.0, 1000.0, 1000.0],
        })
        
        signals = [
            TradeSignal(
                signal_type=SignalType.ENTRY_LONG,
                timestamp=datetime(2026, 1, 1, 0, 15),
                price=Decimal("100"),
            ),
            TradeSignal(
                signal_type=SignalType.EXIT_LONG,
                timestamp=datetime(2026, 1, 1, 0, 30),
                price=Decimal("100"),
            ),
        ]
        
        result = engine._run_with_signals(df, signals, "test", {})
        
        assert abs(result.trades[0].pnl) < 0.01
        assert abs(result.trades[0].pnl_no_cost) < 0.01
