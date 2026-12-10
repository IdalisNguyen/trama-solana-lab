"""
Backtest Engine

Paper backtest supporting both long and short positions with:
- DEX fee modeling
- Estimated slippage (based on pool liquidity / trade size)
- Per-side statistics (long vs short performance)
- Comparison metrics with and without costs
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

import numpy as np
import pandas as pd

from lab.strategy.base import BaseStrategy, PositionSide, SignalType


@dataclass
class TradeResult:
    """Result of a single trade."""
    
    side: PositionSide
    
    entry_time: datetime
    exit_time: Optional[datetime]
    
    entry_price: float
    exit_price: Optional[float]
    
    position_size: float
    
    pnl: Optional[float] = None
    pnl_pct: Optional[float] = None
    pnl_no_cost: Optional[float] = None
    pnl_pct_no_cost: Optional[float] = None
    
    exit_reason: Optional[str] = None
    
    fees_paid: float = 0.0
    slippage_cost: float = 0.0
    
    @property
    def is_winner(self) -> bool:
        return (self.pnl or 0) > 0
    
    @property
    def is_winner_no_cost(self) -> bool:
        return (self.pnl_no_cost or 0) > 0


@dataclass
class SideStats:
    """Statistics for one side (long or short)."""
    
    num_trades: int = 0
    num_winners: int = 0
    total_pnl: float = 0.0
    total_pnl_no_cost: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    gross_profit_no_cost: float = 0.0
    gross_loss_no_cost: float = 0.0
    
    @property
    def win_rate(self) -> float:
        if self.num_trades == 0:
            return 0.0
        return self.num_winners / self.num_trades * 100
    
    @property
    def profit_factor(self) -> Optional[float]:
        if self.gross_loss == 0:
            return None
        return self.gross_profit / self.gross_loss
    
    @property
    def profit_factor_no_cost(self) -> Optional[float]:
        if self.gross_loss_no_cost == 0:
            return None
        return self.gross_profit_no_cost / self.gross_loss_no_cost


@dataclass
class BacktestResult:
    """Complete backtest results with per-side breakdown."""
    
    strategy_name: str
    strategy_params: dict[str, Any]
    
    start_date: datetime
    end_date: datetime
    
    initial_capital: float
    final_capital: float
    
    total_return_pct: float
    win_rate: float
    profit_factor: Optional[float]
    max_drawdown_pct: float
    num_trades: int
    
    total_return_pct_no_cost: float
    win_rate_no_cost: float
    profit_factor_no_cost: Optional[float]
    max_drawdown_pct_no_cost: float
    
    long_stats: SideStats = field(default_factory=SideStats)
    short_stats: SideStats = field(default_factory=SideStats)
    
    fee_bps: float = 30.0
    slippage_bps: float = 30.0
    
    trades: list[TradeResult] = field(default_factory=list)
    equity_curve: Optional[pd.Series] = None
    equity_curve_no_cost: Optional[pd.Series] = None
    
    def summary(self) -> dict[str, Any]:
        """Return a summary dict for display/storage."""
        return {
            "strategy": self.strategy_name,
            "period": f"{self.start_date.date()} to {self.end_date.date()}",
            "initial_capital": self.initial_capital,
            "final_capital": round(self.final_capital, 2),
            "total_return_pct": round(self.total_return_pct, 2),
            "total_return_pct_no_cost": round(self.total_return_pct_no_cost, 2),
            "num_trades": self.num_trades,
            "win_rate": round(self.win_rate, 2),
            "profit_factor": round(self.profit_factor, 2) if self.profit_factor else None,
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "long_trades": self.long_stats.num_trades,
            "long_win_rate": round(self.long_stats.win_rate, 2),
            "long_pnl": round(self.long_stats.total_pnl, 2),
            "short_trades": self.short_stats.num_trades,
            "short_win_rate": round(self.short_stats.win_rate, 2),
            "short_pnl": round(self.short_stats.total_pnl, 2),
            "fee_bps": self.fee_bps,
            "slippage_bps": self.slippage_bps,
        }


class BacktestEngine:
    """
    Paper backtest engine supporting long and short positions.
    
    Simulates trading with realistic costs:
    - DEX fees (e.g., 0.3% for most AMMs)
    - Slippage estimated from pool liquidity / trade size
    """

    def __init__(
        self,
        initial_capital: float = 1000.0,
        fee_bps: float = 30.0,
        slippage_bps: float = 30.0,
        pool_liquidity_usd: Optional[float] = None,
    ):
        """
        Initialize the backtest engine.
        
        Args:
            initial_capital: Starting capital in USD
            fee_bps: Trading fee in basis points (30 = 0.3%)
            slippage_bps: Base slippage in basis points
            pool_liquidity_usd: Pool liquidity for dynamic slippage calculation
        """
        self.initial_capital = initial_capital
        self.fee_bps = fee_bps
        self.slippage_bps = slippage_bps
        self.pool_liquidity_usd = pool_liquidity_usd

    def estimate_slippage(self, trade_size: float) -> float:
        """
        Estimate slippage based on trade size relative to pool liquidity.
        
        Uses a simple model: slippage increases with trade size / liquidity.
        """
        if self.pool_liquidity_usd is None or self.pool_liquidity_usd <= 0:
            return self.slippage_bps / 10000
        
        base_slippage = self.slippage_bps / 10000
        impact_ratio = trade_size / self.pool_liquidity_usd
        additional_slippage = impact_ratio * 0.5
        
        return base_slippage + additional_slippage

    def _apply_entry_costs(
        self,
        price: float,
        size: float,
        side: PositionSide,
    ) -> tuple[float, float, float]:
        """
        Calculate effective entry price with costs.
        
        For longs: price increases (you pay more)
        For shorts: price decreases (you receive less when borrowing)
        
        Returns:
            (effective_price, fees, slippage_cost)
        """
        fees = size * (self.fee_bps / 10000)
        slippage_pct = self.estimate_slippage(size)
        slippage_cost = size * slippage_pct
        
        if side == PositionSide.LONG:
            effective_price = price * (1 + slippage_pct)
        else:
            effective_price = price * (1 - slippage_pct)
        
        return effective_price, fees, slippage_cost

    def _apply_exit_costs(
        self,
        price: float,
        size: float,
        side: PositionSide,
    ) -> tuple[float, float, float]:
        """
        Calculate effective exit price with costs.
        
        For longs: price decreases (you receive less)
        For shorts: price increases (you pay more to close)
        
        Returns:
            (effective_price, fees, slippage_cost)
        """
        fees = size * (self.fee_bps / 10000)
        slippage_pct = self.estimate_slippage(size)
        slippage_cost = size * slippage_pct
        
        if side == PositionSide.LONG:
            effective_price = price * (1 - slippage_pct)
        else:
            effective_price = price * (1 + slippage_pct)
        
        return effective_price, fees, slippage_cost

    def run(
        self,
        df: pd.DataFrame,
        strategy: BaseStrategy,
    ) -> BacktestResult:
        """
        Run backtest on the given data with the specified strategy.
        
        Args:
            df: DataFrame with OHLCV data
            strategy: Strategy instance to use
        
        Returns:
            BacktestResult with all metrics and trades
        """
        prepared_df = strategy.prepare(df)
        signals = strategy.generate_signals(prepared_df)
        
        capital = self.initial_capital
        capital_no_cost = self.initial_capital
        
        trades: list[TradeResult] = []
        equity_history: list[tuple[datetime, float]] = []
        equity_history_no_cost: list[tuple[datetime, float]] = []
        
        long_position: Optional[dict[str, Any]] = None
        short_position: Optional[dict[str, Any]] = None
        long_position_no_cost: Optional[dict[str, Any]] = None
        short_position_no_cost: Optional[dict[str, Any]] = None
        
        signal_idx = 0
        
        for _, row in prepared_df.iterrows():
            ts = row["timestamp"]
            if isinstance(ts, pd.Timestamp):
                ts = ts.to_pydatetime()
            
            equity_history.append((ts, capital))
            equity_history_no_cost.append((ts, capital_no_cost))
            
            while signal_idx < len(signals) and signals[signal_idx].timestamp <= ts:
                signal = signals[signal_idx]
                signal_idx += 1
                price = float(signal.price)
                
                if signal.signal_type == SignalType.ENTRY_LONG and long_position is None:
                    eff_price, fees, slippage = self._apply_entry_costs(
                        price, capital, PositionSide.LONG
                    )
                    tokens = (capital - fees - slippage) / eff_price
                    
                    long_position = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "effective_entry_price": eff_price,
                        "tokens": tokens,
                        "capital_used": capital,
                        "fees": fees,
                        "slippage": slippage,
                    }
                    long_position_no_cost = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": capital_no_cost / price,
                        "capital_used": capital_no_cost,
                    }
                
                elif signal.signal_type == SignalType.EXIT_LONG and long_position is not None:
                    exit_value_before = long_position["tokens"] * price
                    eff_price, exit_fees, exit_slip = self._apply_exit_costs(
                        price, exit_value_before, PositionSide.LONG
                    )
                    exit_value = long_position["tokens"] * eff_price - exit_fees
                    
                    total_fees = long_position["fees"] + exit_fees
                    total_slip = long_position["slippage"] + exit_slip
                    
                    pnl = exit_value - long_position["capital_used"]
                    pnl_pct = pnl / long_position["capital_used"]
                    
                    exit_no_cost = long_position_no_cost["tokens"] * price
                    pnl_no_cost = exit_no_cost - long_position_no_cost["capital_used"]
                    pnl_pct_no_cost = pnl_no_cost / long_position_no_cost["capital_used"]
                    
                    trades.append(TradeResult(
                        side=PositionSide.LONG,
                        entry_time=long_position["entry_time"],
                        exit_time=signal.timestamp,
                        entry_price=long_position["entry_price"],
                        exit_price=price,
                        position_size=long_position["capital_used"],
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                        pnl_no_cost=pnl_no_cost,
                        pnl_pct_no_cost=pnl_pct_no_cost,
                        exit_reason=signal.exit_reason,
                        fees_paid=total_fees,
                        slippage_cost=total_slip,
                    ))
                    
                    capital = capital + pnl
                    capital_no_cost = capital_no_cost + pnl_no_cost
                    long_position = None
                    long_position_no_cost = None
                
                elif signal.signal_type == SignalType.ENTRY_SHORT and short_position is None:
                    eff_price, fees, slippage = self._apply_entry_costs(
                        price, capital, PositionSide.SHORT
                    )
                    notional = capital - fees - slippage
                    tokens = notional / price
                    
                    short_position = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "effective_entry_price": eff_price,
                        "tokens": tokens,
                        "capital_used": capital,
                        "notional": notional,
                        "fees": fees,
                        "slippage": slippage,
                    }
                    short_position_no_cost = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": capital_no_cost / price,
                        "capital_used": capital_no_cost,
                    }
                
                elif signal.signal_type == SignalType.EXIT_SHORT and short_position is not None:
                    close_value = short_position["tokens"] * price
                    eff_price, exit_fees, exit_slip = self._apply_exit_costs(
                        price, close_value, PositionSide.SHORT
                    )
                    
                    pnl = short_position["notional"] - (short_position["tokens"] * eff_price) - exit_fees
                    pnl_pct = pnl / short_position["capital_used"]
                    
                    total_fees = short_position["fees"] + exit_fees
                    total_slip = short_position["slippage"] + exit_slip
                    
                    pnl_no_cost = (short_position_no_cost["entry_price"] - price) * short_position_no_cost["tokens"]
                    pnl_pct_no_cost = pnl_no_cost / short_position_no_cost["capital_used"]
                    
                    trades.append(TradeResult(
                        side=PositionSide.SHORT,
                        entry_time=short_position["entry_time"],
                        exit_time=signal.timestamp,
                        entry_price=short_position["entry_price"],
                        exit_price=price,
                        position_size=short_position["capital_used"],
                        pnl=pnl,
                        pnl_pct=pnl_pct,
                        pnl_no_cost=pnl_no_cost,
                        pnl_pct_no_cost=pnl_pct_no_cost,
                        exit_reason=signal.exit_reason,
                        fees_paid=total_fees,
                        slippage_cost=total_slip,
                    ))
                    
                    capital = capital + pnl
                    capital_no_cost = capital_no_cost + pnl_no_cost
                    short_position = None
                    short_position_no_cost = None
        
        equity_df = pd.DataFrame(equity_history, columns=["timestamp", "equity"])
        equity_df = equity_df.set_index("timestamp")
        
        equity_df_no_cost = pd.DataFrame(equity_history_no_cost, columns=["timestamp", "equity"])
        equity_df_no_cost = equity_df_no_cost.set_index("timestamp")
        
        metrics = self._calculate_metrics(trades, equity_df["equity"])
        metrics_no_cost = self._calculate_metrics_no_cost(trades, equity_df_no_cost["equity"])
        long_stats = self._calculate_side_stats(trades, PositionSide.LONG)
        short_stats = self._calculate_side_stats(trades, PositionSide.SHORT)
        
        start_date = prepared_df["timestamp"].min()
        end_date = prepared_df["timestamp"].max()
        if isinstance(start_date, pd.Timestamp):
            start_date = start_date.to_pydatetime()
        if isinstance(end_date, pd.Timestamp):
            end_date = end_date.to_pydatetime()
        
        return BacktestResult(
            strategy_name=strategy.name,
            strategy_params=strategy.params,
            start_date=start_date,
            end_date=end_date,
            initial_capital=self.initial_capital,
            final_capital=capital,
            fee_bps=self.fee_bps,
            slippage_bps=self.slippage_bps,
            trades=trades,
            equity_curve=equity_df["equity"],
            equity_curve_no_cost=equity_df_no_cost["equity"],
            long_stats=long_stats,
            short_stats=short_stats,
            **metrics,
            **metrics_no_cost,
        )

    def _calculate_side_stats(
        self,
        trades: list[TradeResult],
        side: PositionSide,
    ) -> SideStats:
        """Calculate statistics for one side."""
        side_trades = [t for t in trades if t.side == side]
        
        if not side_trades:
            return SideStats()
        
        return SideStats(
            num_trades=len(side_trades),
            num_winners=sum(1 for t in side_trades if t.is_winner),
            total_pnl=sum(t.pnl or 0 for t in side_trades),
            total_pnl_no_cost=sum(t.pnl_no_cost or 0 for t in side_trades),
            gross_profit=sum(t.pnl for t in side_trades if t.pnl and t.pnl > 0),
            gross_loss=abs(sum(t.pnl for t in side_trades if t.pnl and t.pnl < 0)),
            gross_profit_no_cost=sum(t.pnl_no_cost for t in side_trades if t.pnl_no_cost and t.pnl_no_cost > 0),
            gross_loss_no_cost=abs(sum(t.pnl_no_cost for t in side_trades if t.pnl_no_cost and t.pnl_no_cost < 0)),
        )

    def _calculate_metrics(
        self,
        trades: list[TradeResult],
        equity_curve: pd.Series,
    ) -> dict[str, Any]:
        """Calculate backtest metrics with costs."""
        if not trades:
            return {
                "total_return_pct": 0.0,
                "win_rate": 0.0,
                "profit_factor": None,
                "max_drawdown_pct": 0.0,
                "num_trades": 0,
            }
        
        total_return_pct = (equity_curve.iloc[-1] - self.initial_capital) / self.initial_capital * 100
        
        winners = sum(1 for t in trades if t.is_winner)
        win_rate = winners / len(trades) * 100
        
        gross_profit = sum(t.pnl for t in trades if t.pnl and t.pnl > 0)
        gross_loss = abs(sum(t.pnl for t in trades if t.pnl and t.pnl < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
        
        rolling_max = equity_curve.expanding().max()
        drawdowns = (equity_curve - rolling_max) / rolling_max
        max_drawdown_pct = abs(drawdowns.min()) * 100
        
        return {
            "total_return_pct": total_return_pct,
            "win_rate": win_rate,
            "profit_factor": profit_factor,
            "max_drawdown_pct": max_drawdown_pct,
            "num_trades": len(trades),
        }

    def _calculate_metrics_no_cost(
        self,
        trades: list[TradeResult],
        equity_curve: pd.Series,
    ) -> dict[str, Any]:
        """Calculate backtest metrics without costs."""
        if not trades:
            return {
                "total_return_pct_no_cost": 0.0,
                "win_rate_no_cost": 0.0,
                "profit_factor_no_cost": None,
                "max_drawdown_pct_no_cost": 0.0,
            }
        
        total_return_pct = (equity_curve.iloc[-1] - self.initial_capital) / self.initial_capital * 100
        
        winners = sum(1 for t in trades if t.is_winner_no_cost)
        win_rate = winners / len(trades) * 100
        
        gross_profit = sum(t.pnl_no_cost for t in trades if t.pnl_no_cost and t.pnl_no_cost > 0)
        gross_loss = abs(sum(t.pnl_no_cost for t in trades if t.pnl_no_cost and t.pnl_no_cost < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
        
        rolling_max = equity_curve.expanding().max()
        drawdowns = (equity_curve - rolling_max) / rolling_max
        max_drawdown_pct = abs(drawdowns.min()) * 100
        
        return {
            "total_return_pct_no_cost": total_return_pct,
            "win_rate_no_cost": win_rate,
            "profit_factor_no_cost": profit_factor,
            "max_drawdown_pct_no_cost": max_drawdown_pct,
        }
