"""Trading strategies for the backtest engine."""

from lab.strategy.base import BaseStrategy, PositionSide, SignalType, TradeSignal
from lab.strategy.dip_desk import (
    DipDeskLongStrategy,
    DipDeskParams,
    DipDeskShortStrategy,
    MultiTimeframeData,
    ShortTrailState,
    advance_short_trail,
    replay_short_trail,
)
from lab.strategy.example import EMACrossStrategy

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
    "ShortTrailState",
    "advance_short_trail",
    "replay_short_trail",
]
