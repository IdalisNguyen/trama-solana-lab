"""Trading strategies for the backtest engine."""

from lab.strategy.base import BaseStrategy, PositionSide, SignalType, TradeSignal
from lab.strategy.example import EMACrossStrategy
from lab.strategy.dip_desk import (
    DipDeskLongStrategy,
    DipDeskShortStrategy,
    DipDeskParams,
    MultiTimeframeData,
)

__all__ = [
    "BaseStrategy",
    "PositionSide",
    "SignalType",
    "TradeSignal",
    "EMACrossStrategy",
    "DipDeskLongStrategy",
    "DipDeskShortStrategy",
    "DipDeskParams",
    "MultiTimeframeData",
]
