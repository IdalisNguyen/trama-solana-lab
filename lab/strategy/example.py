"""
Simple Example Strategy

A minimal strategy for testing the backtest engine.
Demonstrates the pluggable strategy interface with both long and short signals.

Entry: EMA crossover (fast crosses slow)
Exit: Reverse crossover or stop loss

This is a placeholder - real strategies will be user-defined.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

import numpy as np
import pandas as pd

from lab.strategy.base import BaseStrategy, SignalType, TradeSignal


@dataclass 
class EMACrossParams:
    """Parameters for EMA crossover strategy."""
    
    fast_period: int = 12
    slow_period: int = 26
    stop_loss_pct: float = 0.02
    enable_shorts: bool = False


class EMACrossStrategy(BaseStrategy):
    """
    Simple EMA crossover strategy for testing.
    
    Long entry: fast EMA crosses above slow EMA
    Long exit: fast EMA crosses below slow EMA or stop loss
    Short entry: fast EMA crosses below slow EMA (if enabled)
    Short exit: fast EMA crosses above slow EMA or stop loss
    """

    def __init__(
        self,
        fast_period: int = 12,
        slow_period: int = 26,
        stop_loss_pct: float = 0.02,
        enable_shorts: bool = False,
    ):
        self._params = EMACrossParams(
            fast_period=fast_period,
            slow_period=slow_period,
            stop_loss_pct=stop_loss_pct,
            enable_shorts=enable_shorts,
        )

    @property
    def name(self) -> str:
        return "ema_cross"

    @property
    def params(self) -> dict[str, Any]:
        return {
            "fast_period": self._params.fast_period,
            "slow_period": self._params.slow_period,
            "stop_loss_pct": self._params.stop_loss_pct,
            "enable_shorts": self._params.enable_shorts,
        }

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """Add EMA indicators to the DataFrame."""
        self.validate_dataframe(df)
        
        df = df.copy()
        
        df["ema_fast"] = df["close"].ewm(span=self._params.fast_period, adjust=False).mean()
        df["ema_slow"] = df["close"].ewm(span=self._params.slow_period, adjust=False).mean()
        
        df["ema_fast_prev"] = df["ema_fast"].shift(1)
        df["ema_slow_prev"] = df["ema_slow"].shift(1)
        
        return df

    def generate_signals(self, df: pd.DataFrame) -> list[TradeSignal]:
        """Generate entry and exit signals based on EMA crossovers."""
        signals: list[TradeSignal] = []
        
        in_long = False
        in_short = False
        entry_price: Optional[float] = None
        stop_loss: Optional[float] = None
        
        for i in range(1, len(df)):
            row = df.iloc[i]
            
            ts = row["timestamp"]
            if isinstance(ts, pd.Timestamp):
                ts = ts.to_pydatetime()
            
            close = float(row["close"])
            low = float(row["low"])
            high = float(row["high"])
            
            ema_fast = row["ema_fast"]
            ema_slow = row["ema_slow"]
            ema_fast_prev = row["ema_fast_prev"]
            ema_slow_prev = row["ema_slow_prev"]
            
            if any(np.isnan([ema_fast, ema_slow, ema_fast_prev, ema_slow_prev])):
                continue
            
            bullish_cross = ema_fast_prev <= ema_slow_prev and ema_fast > ema_slow
            bearish_cross = ema_fast_prev >= ema_slow_prev and ema_fast < ema_slow
            
            if in_long:
                exit_reason: Optional[str] = None
                exit_price = close
                
                if stop_loss is not None and low <= stop_loss:
                    exit_reason = "stop_loss"
                    exit_price = stop_loss
                elif bearish_cross:
                    exit_reason = "signal_exit"
                
                if exit_reason:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_LONG,
                        timestamp=ts,
                        price=Decimal(str(exit_price)),
                        exit_reason=exit_reason,
                    ))
                    in_long = False
                    entry_price = None
                    stop_loss = None
            
            if in_short:
                exit_reason = None
                exit_price = close
                
                if stop_loss is not None and high >= stop_loss:
                    exit_reason = "stop_loss"
                    exit_price = stop_loss
                elif bullish_cross:
                    exit_reason = "signal_exit"
                
                if exit_reason:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_SHORT,
                        timestamp=ts,
                        price=Decimal(str(exit_price)),
                        exit_reason=exit_reason,
                    ))
                    in_short = False
                    entry_price = None
                    stop_loss = None
            
            if not in_long and not in_short:
                if bullish_cross:
                    entry_price = close
                    stop_loss = close * (1 - self._params.stop_loss_pct)
                    
                    signals.append(TradeSignal(
                        signal_type=SignalType.ENTRY_LONG,
                        timestamp=ts,
                        price=Decimal(str(close)),
                        stop_loss=Decimal(str(stop_loss)),
                    ))
                    in_long = True
                
                elif bearish_cross and self._params.enable_shorts:
                    entry_price = close
                    stop_loss = close * (1 + self._params.stop_loss_pct)
                    
                    signals.append(TradeSignal(
                        signal_type=SignalType.ENTRY_SHORT,
                        timestamp=ts,
                        price=Decimal(str(close)),
                        stop_loss=Decimal(str(stop_loss)),
                    ))
                    in_short = True
        
        return signals
