"""
FVG (Fair Value Gap) and IFVG (Inverse FVG) zone detection.

Zones are computed on 1h bars per the strategy spec.

IMPORTANT: Zones are point-in-time. Each zone has:
- valid_from: timestamp when the zone becomes known (close of bar c3)
- invalid_from: timestamp when zone is invalidated (close of invalidating bar), or None

When evaluating signals at time T, only use zones where:
  valid_from <= T < invalid_from (or invalid_from is None)

Additionally, per spec, only consider zones from the most recent 200 1h bars.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

import numpy as np
import pandas as pd


class ZoneType(StrEnum):
    """Type of FVG zone."""

    FVG = "FVG"
    IFVG = "IFVG"
    FVG_PLUS_IFVG = "FVG + IFVG"


class ZoneSide(StrEnum):
    """Side the zone is valid for."""

    LONG = "long"
    SHORT = "short"


@dataclass
class FVGZone:
    """
    A Fair Value Gap zone with point-in-time validity.

    Attributes:
        lo: Lower bound of zone
        hi: Upper bound of zone
        zone_type: FVG or IFVG
        side: LONG or SHORT
        valid_from: Timestamp when zone becomes known (close time of bar c3)
        invalid_from: Timestamp when zone is invalidated, or None if still valid
        bar_index: Index of bar c3 in the original dataframe
        flip_time: For IFVG, when the flip occurred (None for FVG)
    """

    lo: float
    hi: float
    zone_type: ZoneType
    side: ZoneSide
    valid_from: datetime
    invalid_from: datetime | None = None
    bar_index: int = 0
    flip_time: datetime | None = None

    def is_valid_at(self, timestamp: datetime) -> bool:
        """Check if zone is valid at the given timestamp."""
        if timestamp < self.valid_from:
            return False
        if self.invalid_from is not None and timestamp >= self.invalid_from:
            return False
        return True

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
            from math import floor, log10
            return round(x, -int(floor(log10(abs(x)))) + (digits - 1))

        lo_rounded = round_sig(self.lo, precision_digits)
        hi_rounded = round_sig(self.hi, precision_digits)

        return f"{self.side.value}:{lo_rounded}:{hi_rounded}"


def detect_fvg_zones_pit(
    df_1h: pd.DataFrame,
    side: ZoneSide,
) -> list[FVGZone]:
    """
    Detect FVG and IFVG zones with point-in-time validity tracking.

    For each triple of consecutive closed 1h bars (c1, c2, c3):
    - Bullish FVG: c3.low > c1.high, zone = [c1.high, c3.low]
    - Bearish FVG: c3.high < c1.low, zone = [c3.high, c1.low]

    Each zone tracks:
    - valid_from: when zone is known (close of c3 = open of c3 + 1h)
    - invalid_from: when first invalidating close occurs

    Invalidation uses closes only (wicks don't count).

    Long zones:
    - Bullish FVG: invalidated when close < lo
    - Bearish FVG flips to IFVG when close > hi, then invalidated when close < lo

    Short zones:
    - Bearish FVG: invalidated when close > hi
    - Bullish FVG flips to IFVG when close < lo, then invalidated when close > hi

    Args:
        df_1h: 1h OHLCV DataFrame with columns: timestamp, open, high, low, close
        side: Which side to compute zones for

    Returns:
        List of FVGZone objects with point-in-time validity
    """
    if len(df_1h) < 3:
        return []

    zones: list[FVGZone] = []

    closes = df_1h["close"].values
    highs = df_1h["high"].values
    lows = df_1h["low"].values
    timestamps = df_1h["timestamp"].values

    def to_datetime(ts: np.datetime64) -> datetime:
        if isinstance(ts, np.datetime64):
            return pd.Timestamp(ts).to_pydatetime()
        return ts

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

        c3_open_time = to_datetime(timestamps[i])
        valid_from = c3_open_time + timedelta(hours=1)

        if side == ZoneSide.LONG:
            if is_bullish_fvg:
                invalid_from = None
                for j in range(i + 1, len(df_1h)):
                    if closes[j] < zone_lo:
                        invalid_from = to_datetime(timestamps[j]) + timedelta(hours=1)
                        break

                zones.append(FVGZone(
                    lo=zone_lo,
                    hi=zone_hi,
                    zone_type=ZoneType.FVG,
                    side=side,
                    valid_from=valid_from,
                    invalid_from=invalid_from,
                    bar_index=i,
                ))
            else:
                flip_time = None
                flip_idx = None
                for j in range(i + 1, len(df_1h)):
                    if closes[j] > zone_hi:
                        flip_time = to_datetime(timestamps[j]) + timedelta(hours=1)
                        flip_idx = j
                        break

                if flip_time is not None:
                    invalid_from = None
                    for j in range(flip_idx + 1, len(df_1h)):
                        if closes[j] < zone_lo:
                            invalid_from = to_datetime(timestamps[j]) + timedelta(hours=1)
                            break

                    zones.append(FVGZone(
                        lo=zone_lo,
                        hi=zone_hi,
                        zone_type=ZoneType.IFVG,
                        side=side,
                        valid_from=flip_time,
                        invalid_from=invalid_from,
                        bar_index=i,
                        flip_time=flip_time,
                    ))

        else:
            if is_bearish_fvg:
                invalid_from = None
                for j in range(i + 1, len(df_1h)):
                    if closes[j] > zone_hi:
                        invalid_from = to_datetime(timestamps[j]) + timedelta(hours=1)
                        break

                zones.append(FVGZone(
                    lo=zone_lo,
                    hi=zone_hi,
                    zone_type=ZoneType.FVG,
                    side=side,
                    valid_from=valid_from,
                    invalid_from=invalid_from,
                    bar_index=i,
                ))
            else:
                flip_time = None
                flip_idx = None
                for j in range(i + 1, len(df_1h)):
                    if closes[j] < zone_lo:
                        flip_time = to_datetime(timestamps[j]) + timedelta(hours=1)
                        flip_idx = j
                        break

                if flip_time is not None:
                    invalid_from = None
                    for j in range(flip_idx + 1, len(df_1h)):
                        if closes[j] > zone_hi:
                            invalid_from = to_datetime(timestamps[j]) + timedelta(hours=1)
                            break

                    zones.append(FVGZone(
                        lo=zone_lo,
                        hi=zone_hi,
                        zone_type=ZoneType.IFVG,
                        side=side,
                        valid_from=flip_time,
                        invalid_from=invalid_from,
                        bar_index=i,
                        flip_time=flip_time,
                    ))

    return zones


def get_valid_zones_at(
    all_zones: list[FVGZone],
    timestamp: datetime,
    df_1h: pd.DataFrame,
    window_bars: int = 200,
) -> list[FVGZone]:
    """
    Get zones that are valid at a specific timestamp within the lookback window.

    The 200-bar window is based on the zone's creation candle (c3 bar_index),
    NOT the valid_from timestamp. This matters for IFVGs where valid_from is
    the flip time, which could be much later than zone creation.

    Args:
        all_zones: List of all detected zones with PIT validity
        timestamp: The timestamp to check validity at
        df_1h: 1h DataFrame to determine the lookback window
        window_bars: Number of 1h bars to look back (default 200 per spec)

    Returns:
        List of zones valid at the given timestamp
    """
    if df_1h.empty:
        return []

    timestamps_1h = df_1h["timestamp"].values
    ts_np = np.datetime64(timestamp)

    closed_mask = timestamps_1h + np.timedelta64(1, "h") <= ts_np
    closed_indices = np.flatnonzero(closed_mask)

    if len(closed_indices) == 0:
        return []

    current_bar_index = closed_indices[-1]
    min_bar_index = max(0, current_bar_index - window_bars + 1)

    valid_zones = []
    for zone in all_zones:
        if not zone.is_valid_at(timestamp):
            continue

        if zone.bar_index < min_bar_index:
            continue

        valid_zones.append(zone)

    return valid_zones


def detect_fvg_zones(
    df_1h: pd.DataFrame,
    side: ZoneSide,
) -> list[FVGZone]:
    """
    Detect FVG and IFVG zones (point-in-time version).

    This is an alias for detect_fvg_zones_pit for backward compatibility.
    """
    return detect_fvg_zones_pit(df_1h, side)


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
) -> FVGZone | None:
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
