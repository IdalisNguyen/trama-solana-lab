"""Tests for FVG/IFVG zone detection."""

import pandas as pd
import numpy as np
import pytest
from datetime import datetime, timedelta

from lab.indicators.zones import (
    FVGZone,
    ZoneType,
    ZoneSide,
    detect_fvg_zones_pit,
    get_valid_zones_at,
    check_zone_touch,
    pick_zone,
)


def make_1h_df(
    ohlcv_data: list[tuple[float, float, float, float, float]],
) -> pd.DataFrame:
    """Create 1h DataFrame from OHLCV tuples."""
    base_time = datetime(2026, 12, 1, 0, 0, 0)
    
    return pd.DataFrame([
        {
            "timestamp": base_time + timedelta(hours=i),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v,
        }
        for i, (o, h, l, c, v) in enumerate(ohlcv_data)
    ])


class TestFVGDetection:
    """Test FVG zone detection."""

    def test_bullish_fvg(self) -> None:
        """Test bullish FVG detection: c3.low > c1.high."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        assert len(zones) >= 1
        assert zones[0].zone_type == ZoneType.FVG
        assert zones[0].lo == 102
        assert zones[0].hi == 105

    def test_bearish_fvg(self) -> None:
        """Test bearish FVG detection: c3.high < c1.low."""
        df = make_1h_df([
            (110, 112, 108, 109, 1000),
            (108, 110, 105, 106, 1000),
            (103, 105, 100, 102, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.SHORT)
        
        assert len(zones) >= 1
        assert zones[0].zone_type == ZoneType.FVG
        assert zones[0].lo == 105
        assert zones[0].hi == 108

    def test_no_fvg_when_overlapping(self) -> None:
        """Test no FVG when candles overlap."""
        df = make_1h_df([
            (100, 105, 99, 103, 1000),
            (103, 108, 102, 106, 1000),
            (106, 108, 104, 107, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        assert len(zones) == 0

    def test_bullish_fvg_invalidation_marked(self) -> None:
        """Test bullish FVG invalidation: invalid_from is set when close < lo."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
            (109, 110, 108, 109, 1000),
            (108, 109, 100, 101, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        invalidated = [z for z in zones if z.invalid_from is not None]
        assert len(invalidated) >= 1

    def test_zone_valid_from_set(self) -> None:
        """Test zone valid_from is set to c3 close time."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        assert len(zones) >= 1
        c3_close_time = df.iloc[2]["timestamp"] + timedelta(hours=1)
        assert zones[0].valid_from == c3_close_time

    def test_ifvg_flip(self) -> None:
        """Test IFVG: bearish FVG flips when close > hi, then valid for longs."""
        df = make_1h_df([
            (110, 112, 108, 109, 1000),
            (108, 110, 105, 106, 1000),
            (103, 105, 100, 102, 1000),
            (102, 115, 101, 114, 1000),
            (114, 118, 112, 116, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        ifvg_zones = [z for z in zones if z.zone_type == ZoneType.IFVG]
        assert len(ifvg_zones) >= 1
        assert ifvg_zones[0].flip_time is not None


class TestPointInTime:
    """Test point-in-time zone validity."""

    def test_zone_not_valid_before_formation(self) -> None:
        """Zone not valid before it forms."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        assert len(zones) >= 1
        
        before = zones[0].valid_from - timedelta(hours=1)
        valid = get_valid_zones_at(zones, before, df)
        assert len(valid) == 0

    def test_zone_valid_after_formation(self) -> None:
        """Zone valid after it forms."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        assert len(zones) >= 1
        
        at_formation = zones[0].valid_from
        valid = get_valid_zones_at(zones, at_formation, df)
        assert zones[0] in valid

    def test_zone_not_valid_after_invalidation(self) -> None:
        """Zone not valid after invalidation."""
        df = make_1h_df([
            (100, 102, 99, 101, 1000),
            (101, 105, 100, 104, 1000),
            (106, 110, 105, 109, 1000),
            (109, 110, 108, 109, 1000),
            (108, 109, 100, 101, 1000),
        ])
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        invalidated = [z for z in zones if z.invalid_from is not None]
        if invalidated:
            zone = invalidated[0]
            after = zone.invalid_from + timedelta(hours=1)
            valid = get_valid_zones_at([zone], after, df)
            assert zone not in valid


class TestZoneTouch:
    """Test zone touch detection."""

    def test_long_zone_touch(self) -> None:
        """Test long zone touch: range overlaps, bullish, close > lo."""
        zone = FVGZone(
            lo=100.0,
            hi=105.0,
            zone_type=ZoneType.FVG,
            side=ZoneSide.LONG,
            valid_from=datetime(2026, 1, 1, 1, 0),
            bar_index=0,
        )
        
        result = check_zone_touch(
            zone=zone,
            range_high=106.0,
            range_low=101.0,
            last_close=103.0,
            is_bullish_candle=True,
            is_bearish_candle=False,
        )
        
        assert result is True

    def test_long_zone_no_touch_bearish(self) -> None:
        """Test long zone not touched when candle is bearish."""
        zone = FVGZone(
            lo=100.0,
            hi=105.0,
            zone_type=ZoneType.FVG,
            side=ZoneSide.LONG,
            valid_from=datetime(2026, 1, 1, 1, 0),
            bar_index=0,
        )
        
        result = check_zone_touch(
            zone=zone,
            range_high=106.0,
            range_low=101.0,
            last_close=103.0,
            is_bullish_candle=False,
            is_bearish_candle=True,
        )
        
        assert result is False

    def test_short_zone_touch(self) -> None:
        """Test short zone touch: range overlaps, bearish, close < hi."""
        zone = FVGZone(
            lo=100.0,
            hi=105.0,
            zone_type=ZoneType.FVG,
            side=ZoneSide.SHORT,
            valid_from=datetime(2026, 1, 1, 1, 0),
            bar_index=0,
        )
        
        result = check_zone_touch(
            zone=zone,
            range_high=104.0,
            range_low=99.0,
            last_close=102.0,
            is_bullish_candle=False,
            is_bearish_candle=True,
        )
        
        assert result is True


class TestZonePick:
    """Test zone picking logic."""

    def test_pick_highest_score(self) -> None:
        """Test picking zone with highest score."""
        z1 = FVGZone(lo=100, hi=102, zone_type=ZoneType.FVG, side=ZoneSide.LONG, 
                     valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        z2 = FVGZone(lo=103, hi=108, zone_type=ZoneType.FVG, side=ZoneSide.LONG,
                     valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        
        result = pick_zone([z1, z2], ZoneSide.LONG)
        
        assert result == z2

    def test_pure_ifvg_skipped(self) -> None:
        """Test pure IFVG zone is skipped (F3 rule)."""
        z1 = FVGZone(lo=100, hi=105, zone_type=ZoneType.IFVG, side=ZoneSide.LONG,
                     valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        
        result = pick_zone([z1], ZoneSide.LONG)
        
        assert result is None

    def test_fvg_plus_ifvg_not_skipped(self) -> None:
        """Test FVG + IFVG is valid."""
        z1 = FVGZone(lo=100, hi=105, zone_type=ZoneType.FVG, side=ZoneSide.LONG,
                     valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        z2 = FVGZone(lo=102, hi=107, zone_type=ZoneType.IFVG, side=ZoneSide.LONG,
                     valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        
        result = pick_zone([z1, z2], ZoneSide.LONG)
        
        assert result is not None


class TestZoneKey:
    """Test zone key generation."""

    def test_zone_key_relative_precision(self) -> None:
        """Test zone key uses relative precision for tiny prices."""
        z1 = FVGZone(lo=0.00001234, hi=0.00001256, zone_type=ZoneType.FVG,
                     side=ZoneSide.LONG, valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        
        key = z1.zone_key(precision_digits=4)
        
        assert "long" in key
        assert "0.00001234" not in key

    def test_zone_key_uniqueness(self) -> None:
        """Test different zones have different keys."""
        z1 = FVGZone(lo=100.0, hi=105.0, zone_type=ZoneType.FVG,
                     side=ZoneSide.LONG, valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        z2 = FVGZone(lo=100.0, hi=106.0, zone_type=ZoneType.FVG,
                     side=ZoneSide.LONG, valid_from=datetime(2026, 1, 1, 1, 0), bar_index=0)
        
        assert z1.zone_key() != z2.zone_key()
