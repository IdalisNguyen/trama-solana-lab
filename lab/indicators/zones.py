"""
FVG (Fair Value Gap) and IFVG (Inverse FVG) zone detection.

Zones are computed on 1h bars per the strategy spec.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

import numpy as np
import pandas as pd


class ZoneType(str, Enum):
    """Type of FVG zone."""
    
    FVG = "FVG"
    IFVG = "IFVG"
    FVG_PLUS_IFVG = "FVG + IFVG"


class ZoneSide(str, Enum):
    """Side the zone is valid for."""
    
    LONG = "long"
    SHORT = "short"


@dataclass
class FVGZone:
    """A Fair Value Gap zone."""
    
    lo: float
    hi: float
    zone_type: ZoneType
    side: ZoneSide
    created_at: datetime
    bar_index: int
    
    def overlaps(self, other: "FVGZone") -> bool:
        """Check if this zone overlaps with another (closed interval)."""
        return self.lo <= other.hi and self.hi >= other.lo
    
    def zone_key(self, precision_digits: int = 6) -> str:
        """
        Generate a unique key for this zone using relative precision.
        
        Uses significant digits instead of fixed decimals so tiny-price
        tokens work correctly.
        """
        def round_sig(x: float, digits: int) -> float:
            if x == 0:
                return 0
            from math import log10, floor
            return round(x, -int(floor(log10(abs(x)))) + (digits - 1))
        
        lo_rounded = round_sig(self.lo, precision_digits)
        hi_rounded = round_sig(self.hi, precision_digits)
        
        return f"{self.side.value}:{lo_rounded}:{hi_rounded}"


def detect_fvg_zones(
    df_1h: pd.DataFrame,
    side: ZoneSide,
) -> list[FVGZone]:
    """
    Detect FVG and IFVG zones from 1h OHLCV data.
    
    For each triple of consecutive closed 1h bars (c1, c2, c3):
    - Bullish FVG: c3.low > c1.high, zone = [c1.high, c3.low]
    - Bearish FVG: c3.high < c1.low, zone = [c3.high, c1.low]
    
    Invalidation uses closes only (wicks don't count).
    
    Long zones:
    - Bullish FVG kept if no later close < lo
    - Bearish FVG flips to IFVG if some later close > hi,
      then kept if no close < lo after that flip
    
    Short zones:
    - Bearish FVG kept if no later close > hi
    - Bullish FVG flips to IFVG if some later close < lo,
      then kept if no close > hi after that flip
    
    Args:
        df_1h: 1h OHLCV DataFrame with columns: timestamp, open, high, low, close
        side: Which side to compute zones for
    
    Returns:
        List of active FVGZone objects
    """
    if len(df_1h) < 3:
        return []
    
    zones: list[FVGZone] = []
    
    closes = df_1h["close"].values
    highs = df_1h["high"].values
    lows = df_1h["low"].values
    timestamps = df_1h["timestamp"].values
    
    for i in range(2, len(df_1h)):
        c1_high = highs[i - 2]
        c1_low = lows[i - 2]
        c3_high = highs[i]
        c3_low = lows[i]
        
        is_bullish_fvg = c3_low > c1_high
        is_bearish_fvg = c3_high < c1_low
        
        if not is_bullish_fvg and not is_bearish_fvg:
            continue
        
        if is_bullish_fvg:
            zone_lo = c1_high
            zone_hi = c3_low
        else:
            zone_lo = c3_high
            zone_hi = c1_low
        
        after_closes = closes[i + 1:] if i + 1 < len(closes) else np.array([])
        
        ts = timestamps[i]
        if isinstance(ts, np.datetime64):
            ts = pd.Timestamp(ts).to_pydatetime()
        
        if side == ZoneSide.LONG:
            if is_bullish_fvg:
                invalidated = (after_closes < zone_lo).any() if len(after_closes) > 0 else False
                if not invalidated:
                    zones.append(FVGZone(
                        lo=zone_lo,
                        hi=zone_hi,
                        zone_type=ZoneType.FVG,
                        side=side,
                        created_at=ts,
                        bar_index=i,
                    ))
            else:
                flip_indices = np.where(after_closes > zone_hi)[0]
                if len(flip_indices) > 0:
                    flip_idx = flip_indices[0]
                    post_flip_closes = after_closes[flip_idx + 1:]
                    invalidated = (post_flip_closes < zone_lo).any() if len(post_flip_closes) > 0 else False
                    if not invalidated:
                        zones.append(FVGZone(
                            lo=zone_lo,
                            hi=zone_hi,
                            zone_type=ZoneType.IFVG,
                            side=side,
                            created_at=ts,
                            bar_index=i,
                        ))
        
        else:
            if is_bearish_fvg:
                invalidated = (after_closes > zone_hi).any() if len(after_closes) > 0 else False
                if not invalidated:
                    zones.append(FVGZone(
                        lo=zone_lo,
                        hi=zone_hi,
                        zone_type=ZoneType.FVG,
                        side=side,
                        created_at=ts,
                        bar_index=i,
                    ))
            else:
                flip_indices = np.where(after_closes < zone_lo)[0]
                if len(flip_indices) > 0:
                    flip_idx = flip_indices[0]
                    post_flip_closes = after_closes[flip_idx + 1:]
                    invalidated = (post_flip_closes > zone_hi).any() if len(post_flip_closes) > 0 else False
                    if not invalidated:
                        zones.append(FVGZone(
                            lo=zone_lo,
                            hi=zone_hi,
                            zone_type=ZoneType.IFVG,
                            side=side,
                            created_at=ts,
                            bar_index=i,
                        ))
    
    return zones


def check_zone_touch(
    zone: FVGZone,
    range_high: float,
    range_low: float,
    last_close: float,
    is_bullish_candle: bool,
    is_bearish_candle: bool,
) -> bool:
    """
    Check if a zone is touched/hit by the 15m range.
    
    Long hit: range overlaps zone AND bullish candle AND close > zone.lo
    Short hit: range overlaps zone AND bearish candle AND close < zone.hi
    
    Args:
        zone: The FVG zone to check
        range_high: Max high of touch window (last 4 15m bars)
        range_low: Min low of touch window
        last_close: Close of the last 15m candle
        is_bullish_candle: last.close > last.open
        is_bearish_candle: last.close < last.open
    
    Returns:
        True if zone is hit
    """
    overlaps = range_low <= zone.hi and range_high >= zone.lo
    
    if not overlaps:
        return False
    
    if zone.side == ZoneSide.LONG:
        return is_bullish_candle and last_close > zone.lo
    else:
        return is_bearish_candle and last_close < zone.hi


def pick_zone(
    hit_zones: list[FVGZone],
    side: ZoneSide,
) -> Optional[FVGZone]:
    """
    Pick the best zone from hit zones.
    
    For each hit zone, gather kinds of other hits that overlap it (pairwise).
    If both FVG and IFVG overlap, label becomes "FVG + IFVG".
    
    Score = (number of distinct kinds, zone.hi for long or -zone.lo for short)
    Highest score wins.
    
    Pure IFVG zones are skipped (F3 rule) - return None if picked is pure IFVG.
    
    Args:
        hit_zones: List of zones that were hit
        side: Long or short
    
    Returns:
        Best zone, or None if no valid zone (including pure IFVG skip)
    """
    if not hit_zones:
        return None
    
    zone_scores: list[tuple[FVGZone, int, float, ZoneType]] = []
    
    for zone in hit_zones:
        overlapping_kinds: set[ZoneType] = {zone.zone_type}
        
        for other in hit_zones:
            if other is zone:
                continue
            if zone.overlaps(other):
                overlapping_kinds.add(other.zone_type)
        
        if ZoneType.FVG in overlapping_kinds and ZoneType.IFVG in overlapping_kinds:
            effective_type = ZoneType.FVG_PLUS_IFVG
        elif ZoneType.FVG in overlapping_kinds:
            effective_type = ZoneType.FVG
        else:
            effective_type = ZoneType.IFVG
        
        num_kinds = len(overlapping_kinds)
        
        if side == ZoneSide.LONG:
            tiebreaker = zone.hi
        else:
            tiebreaker = -zone.lo
        
        zone_scores.append((zone, num_kinds, tiebreaker, effective_type))
    
    zone_scores.sort(key=lambda x: (x[1], x[2]), reverse=True)
    
    best_zone, _, _, effective_type = zone_scores[0]
    
    if effective_type == ZoneType.IFVG:
        return None
    
    return best_zone
