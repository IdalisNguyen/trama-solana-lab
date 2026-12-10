"""
Backtest Engine

Paper backtest supporting both long and short positions with:
- DEX fee modeling (applied symmetrically on entry and exit)
- Estimated slippage (based on pool liquidity / trade size)
- Per-side statistics (long vs short performance)
- Comparison metrics with and without costs
- Mark-to-market equity tracking
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import pandas as pd

from lab.strategy.base import BaseStrategy, PositionSide, SignalType, TradeSignal


@dataclass
class TradeResult:
    """Result of a single trade."""

    side: PositionSide

    entry_time: datetime
    exit_time: datetime | None

    entry_price: float
    exit_price: float | None

    position_size: float

    pnl: float | None = None
    pnl_pct: float | None = None
    pnl_no_cost: float | None = None
    pnl_pct_no_cost: float | None = None

    r_multiple: float | None = None

    exit_reason: str | None = None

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
    def profit_factor(self) -> float | None:
        if self.gross_loss == 0:
            return None
        return self.gross_profit / self.gross_loss

    @property
    def profit_factor_no_cost(self) -> float | None:
        if self.gross_loss_no_cost == 0:
            return None
        return self.gross_profit_no_cost / self.gross_loss_no_cost

    @property
    def avg_r(self) -> float | None:
        if self.num_trades == 0:
            return None
        return self.total_pnl / self.num_trades if self.num_trades > 0 else 0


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
    profit_factor: float | None
    max_drawdown_pct: float
    num_trades: int

    total_return_pct_no_cost: float
    win_rate_no_cost: float
    profit_factor_no_cost: float | None
    max_drawdown_pct_no_cost: float

    long_stats: SideStats = field(default_factory=SideStats)
    short_stats: SideStats = field(default_factory=SideStats)

    fee_bps: float = 30.0
    slippage_bps: float = 30.0

    trades: list[TradeResult] = field(default_factory=list)
    equity_curve: pd.Series | None = None
    equity_curve_no_cost: pd.Series | None = None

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
    - DEX fees (e.g., 0.3% for most AMMs) - applied once per side
    - Slippage estimated from pool liquidity / trade size

    Cost model:
    - Entry: pay (fee + slippage) on the notional
    - Exit: pay (fee + slippage) on the exit value
    - Total round-trip cost ≈ 2 * (fee + slippage)
    """

    def __init__(
        self,
        initial_capital: float = 1000.0,
        fee_bps: float = 30.0,
        slippage_bps: float = 30.0,
        pool_liquidity_usd: float | None = None,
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

    def _compute_entry_cost(self, notional: float) -> tuple[float, float]:
        """
        Compute entry costs (fee + slippage).

        Returns:
            (total_cost, effective_slippage_rate)
        """
        fee_rate = self.fee_bps / 10000
        slip_rate = self.estimate_slippage(notional)

        fee_cost = notional * fee_rate
        slip_cost = notional * slip_rate

        return fee_cost + slip_cost, slip_rate

    def _compute_exit_cost(self, exit_value: float) -> tuple[float, float]:
        """
        Compute exit costs (fee + slippage).

        Returns:
            (total_cost, effective_slippage_rate)
        """
        fee_rate = self.fee_bps / 10000
        slip_rate = self.estimate_slippage(exit_value)

        fee_cost = exit_value * fee_rate
        slip_cost = exit_value * slip_rate

        return fee_cost + slip_cost, slip_rate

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

        return self._run_with_signals(prepared_df, signals, strategy.name, strategy.params)

    def run_mtf(
        self,
        mtf_data: Any,
        strategy: Any,
    ) -> BacktestResult:
        """
        Run backtest with multi-timeframe data.

        Args:
            mtf_data: MultiTimeframeData object
            strategy: DipDeskLongStrategy or DipDeskShortStrategy

        Returns:
            BacktestResult with all metrics and trades
        """
        prepared = strategy.prepare_mtf(mtf_data)
        signals = strategy.generate_signals_mtf(prepared)

        df_15m = prepared["15m"]

        return self._run_with_signals(df_15m, signals, strategy.name, strategy.params)

    def _run_with_signals(
        self,
        df: pd.DataFrame,
        signals: list[TradeSignal],
        strategy_name: str,
        strategy_params: dict[str, Any],
    ) -> BacktestResult:
        """
        Run backtest with pre-generated signals.
        """
        capital = self.initial_capital
        capital_no_cost = self.initial_capital

        trades: list[TradeResult] = []
        equity_history: list[tuple[datetime, float]] = []
        equity_history_no_cost: list[tuple[datetime, float]] = []

        long_position: dict[str, Any] | None = None
        short_position: dict[str, Any] | None = None
        long_position_no_cost: dict[str, Any] | None = None
        short_position_no_cost: dict[str, Any] | None = None

        signal_idx = 0

        for _, row in df.iterrows():
            ts_open = row["timestamp"]
            if isinstance(ts_open, pd.Timestamp):
                ts_open = ts_open.to_pydatetime()

            ts_close = ts_open + timedelta(minutes=15)

            current_price = float(row["close"])

            mtm_equity = capital
            mtm_equity_no_cost = capital_no_cost

            if long_position:
                unrealized = (current_price - long_position["entry_price"]) * long_position["tokens"]
                mtm_equity = capital + unrealized
            if short_position:
                unrealized = (short_position["entry_price"] - current_price) * short_position["tokens"]
                mtm_equity = capital + unrealized

            if long_position_no_cost:
                unrealized = (current_price - long_position_no_cost["entry_price"]) * long_position_no_cost["tokens"]
                mtm_equity_no_cost = capital_no_cost + unrealized
            if short_position_no_cost:
                unrealized = (short_position_no_cost["entry_price"] - current_price) * short_position_no_cost["tokens"]
                mtm_equity_no_cost = capital_no_cost + unrealized

            equity_history.append((ts_open, mtm_equity))
            equity_history_no_cost.append((ts_open, mtm_equity_no_cost))

            while signal_idx < len(signals) and signals[signal_idx].timestamp <= ts_close:
                signal = signals[signal_idx]
                signal_idx += 1
                price = float(signal.price)

                if signal.signal_type == SignalType.ENTRY_LONG and long_position is None:
                    entry_cost, _ = self._compute_entry_cost(capital)
                    net_capital = capital - entry_cost
                    tokens = net_capital / price

                    long_position = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": tokens,
                        "capital_used": capital,
                        "entry_cost": entry_cost,
                        "stop_loss": float(signal.stop_loss) if signal.stop_loss else None,
                    }

                    tokens_no_cost = capital_no_cost / price
                    long_position_no_cost = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": tokens_no_cost,
                        "capital_used": capital_no_cost,
                    }

                elif signal.signal_type == SignalType.EXIT_LONG and long_position is not None:
                    exit_value_gross = long_position["tokens"] * price
                    exit_cost, _ = self._compute_exit_cost(exit_value_gross)
                    exit_value_net = exit_value_gross - exit_cost

                    total_cost = long_position["entry_cost"] + exit_cost

                    pnl = exit_value_net - long_position["capital_used"]
                    pnl_pct = pnl / long_position["capital_used"]

                    exit_no_cost = long_position_no_cost["tokens"] * price
                    pnl_no_cost = exit_no_cost - long_position_no_cost["capital_used"]
                    pnl_pct_no_cost = pnl_no_cost / long_position_no_cost["capital_used"]

                    r_mult = None
                    if long_position.get("stop_loss"):
                        risk = long_position["entry_price"] - long_position["stop_loss"]
                        if risk > 0:
                            r_mult = (price - long_position["entry_price"]) / risk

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
                        r_multiple=r_mult,
                        exit_reason=signal.exit_reason,
                        fees_paid=total_cost,
                        slippage_cost=0,
                    ))

                    capital = capital + pnl
                    capital_no_cost = capital_no_cost + pnl_no_cost
                    long_position = None
                    long_position_no_cost = None

                elif signal.signal_type == SignalType.ENTRY_SHORT and short_position is None:
                    entry_cost, _ = self._compute_entry_cost(capital)
                    net_capital = capital - entry_cost
                    tokens = net_capital / price

                    short_position = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": tokens,
                        "capital_used": capital,
                        "notional": net_capital,
                        "entry_cost": entry_cost,
                        "stop_loss": float(signal.stop_loss) if signal.stop_loss else None,
                    }

                    tokens_no_cost = capital_no_cost / price
                    short_position_no_cost = {
                        "entry_time": signal.timestamp,
                        "entry_price": price,
                        "tokens": tokens_no_cost,
                        "capital_used": capital_no_cost,
                    }

                elif signal.signal_type == SignalType.EXIT_SHORT and short_position is not None:
                    close_value = short_position["tokens"] * price
                    exit_cost, _ = self._compute_exit_cost(close_value)

                    gross_pnl = short_position["notional"] - close_value
                    total_cost = short_position["entry_cost"] + exit_cost
                    pnl = gross_pnl - total_cost
                    pnl_pct = pnl / short_position["capital_used"]

                    pnl_no_cost = (short_position_no_cost["entry_price"] - price) * short_position_no_cost["tokens"]
                    pnl_pct_no_cost = pnl_no_cost / short_position_no_cost["capital_used"]

                    r_mult = None
                    if short_position.get("stop_loss"):
                        risk = short_position["stop_loss"] - short_position["entry_price"]
                        if risk > 0:
                            r_mult = (short_position["entry_price"] - price) / risk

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
                        r_multiple=r_mult,
                        exit_reason=signal.exit_reason,
                        fees_paid=total_cost,
                        slippage_cost=0,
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

        start_date = df["timestamp"].min()
        end_date = df["timestamp"].max()
        if isinstance(start_date, pd.Timestamp):
            start_date = start_date.to_pydatetime()
        if isinstance(end_date, pd.Timestamp):
            end_date = end_date.to_pydatetime()

        return BacktestResult(
            strategy_name=strategy_name,
            strategy_params=strategy_params,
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
