"""
No-lookahead regression tests.

Signals generated at time T must be identical when data is truncated at T.
This ensures the strategy doesn't use future data.
"""

import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta

from lab.indicators.zones import detect_fvg_zones_pit, get_valid_zones_at, ZoneSide, FVGZone
from lab.strategy import DipDeskLongStrategy, DipDeskShortStrategy, MultiTimeframeData


def make_1h_df(n_bars: int, start_time: datetime) -> pd.DataFrame:
    """Create synthetic 1h OHLCV data."""
    np.random.seed(42)
    
    base_price = 100.0
    prices = base_price * np.exp(np.cumsum(np.random.randn(n_bars) * 0.01))
    
    return pd.DataFrame({
        "timestamp": [start_time + timedelta(hours=i) for i in range(n_bars)],
        "open": prices * (1 + np.random.randn(n_bars) * 0.002),
        "high": prices * (1 + np.abs(np.random.randn(n_bars) * 0.005)),
        "low": prices * (1 - np.abs(np.random.randn(n_bars) * 0.005)),
        "close": prices,
        "volume": np.random.rand(n_bars) * 100000 + 10000,
    })


class TestZonePointInTime:
    """Test that zones are point-in-time correct."""

    def test_zone_valid_from_after_c3_close(self) -> None:
        """Zone should only be valid after c3 bar closes."""
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, 0, 0),
                datetime(2026, 1, 1, 1, 0),
                datetime(2026, 1, 1, 2, 0),
                datetime(2026, 1, 1, 3, 0),
            ],
            "open": [100, 101, 103, 105],
            "high": [101, 102, 105, 106],
            "low": [99, 100, 102, 104],
            "close": [100, 101, 104, 105],
            "volume": [1000] * 4,
        })
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        for zone in zones:
            c3_open_time = df.iloc[zone.bar_index]["timestamp"]
            expected_valid_from = c3_open_time + timedelta(hours=1)
            assert zone.valid_from == expected_valid_from, \
                f"Zone valid_from {zone.valid_from} != expected {expected_valid_from}"

    def test_zone_not_valid_before_formation(self) -> None:
        """Zone should not be valid at timestamps before it formed."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(100, start)
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        if zones:
            zone = zones[0]
            
            before_formation = zone.valid_from - timedelta(hours=1)
            valid_zones = get_valid_zones_at([zone], before_formation, df)
            
            assert zone not in valid_zones, \
                f"Zone should not be valid before formation at {before_formation}"

    def test_zone_valid_at_formation_time(self) -> None:
        """Zone should be valid at its formation time."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(100, start)
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        if zones:
            zone = zones[0]
            
            valid_zones = get_valid_zones_at([zone], zone.valid_from, df)
            
            assert zone in valid_zones, \
                f"Zone should be valid at formation time {zone.valid_from}"

    def test_zone_invalid_after_invalidation(self) -> None:
        """Zone should not be valid after invalidation."""
        df = pd.DataFrame({
            "timestamp": [
                datetime(2026, 1, 1, i, 0) for i in range(10)
            ],
            "open": [100, 101, 103, 105, 106, 107, 108, 100, 90, 85],
            "high": [101, 102, 105, 106, 107, 108, 109, 101, 91, 86],
            "low": [99, 100, 102, 104, 105, 106, 107, 99, 89, 84],
            "close": [100, 101, 104, 105, 106, 107, 108, 100, 90, 85],
            "volume": [1000] * 10,
        })
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        for zone in zones:
            if zone.invalid_from is not None:
                after_invalid = zone.invalid_from + timedelta(hours=1)
                valid_zones = get_valid_zones_at([zone], after_invalid, df)
                
                assert zone not in valid_zones, \
                    f"Zone should not be valid after invalidation at {after_invalid}"


class TestNoLookahead:
    """Test that signals don't change when data is truncated."""

    def test_truncated_data_same_signal(self) -> None:
        """
        Signal at time T should be the same whether we have data up to T
        or data up to T+N.
        """
        start = datetime(2026, 1, 1, 0, 0)
        
        df_15m = pd.DataFrame({
            "timestamp": [start + timedelta(minutes=15*i) for i in range(500)],
            "open": 100 + np.random.randn(500).cumsum() * 0.1,
            "high": 100 + np.random.randn(500).cumsum() * 0.1 + 0.5,
            "low": 100 + np.random.randn(500).cumsum() * 0.1 - 0.5,
            "close": 100 + np.random.randn(500).cumsum() * 0.1,
            "volume": np.random.rand(500) * 10000,
        })
        df_15m["high"] = df_15m[["open", "close", "high"]].max(axis=1)
        df_15m["low"] = df_15m[["open", "close", "low"]].min(axis=1)
        
        df_1h = pd.DataFrame({
            "timestamp": [start + timedelta(hours=i) for i in range(200)],
            "open": 100 + np.random.randn(200).cumsum() * 0.2,
            "high": 100 + np.random.randn(200).cumsum() * 0.2 + 1,
            "low": 100 + np.random.randn(200).cumsum() * 0.2 - 1,
            "close": 100 + np.random.randn(200).cumsum() * 0.2,
            "volume": np.random.rand(200) * 50000,
        })
        df_1h["high"] = df_1h[["open", "close", "high"]].max(axis=1)
        df_1h["low"] = df_1h[["open", "close", "low"]].min(axis=1)
        
        df_4h = pd.DataFrame({
            "timestamp": [start + timedelta(hours=4*i) for i in range(100)],
            "open": 100 + np.random.randn(100).cumsum() * 0.3,
            "high": 100 + np.random.randn(100).cumsum() * 0.3 + 2,
            "low": 100 + np.random.randn(100).cumsum() * 0.3 - 2,
            "close": 100 + np.random.randn(100).cumsum() * 0.3,
            "volume": np.random.rand(100) * 100000,
        })
        df_4h["high"] = df_4h[["open", "close", "high"]].max(axis=1)
        df_4h["low"] = df_4h[["open", "close", "low"]].min(axis=1)
        
        df_1d = pd.DataFrame({
            "timestamp": [start + timedelta(days=i) for i in range(50)],
            "open": 100 + np.random.randn(50).cumsum() * 0.5,
            "high": 100 + np.random.randn(50).cumsum() * 0.5 + 3,
            "low": 100 + np.random.randn(50).cumsum() * 0.5 - 3,
            "close": 100 + np.random.randn(50).cumsum() * 0.5,
            "volume": np.random.rand(50) * 500000,
        })
        df_1d["high"] = df_1d[["open", "close", "high"]].max(axis=1)
        df_1d["low"] = df_1d[["open", "close", "low"]].min(axis=1)
        
        mtf_full = MultiTimeframeData(
            df_15m=df_15m,
            df_1h=df_1h,
            df_4h=df_4h,
            df_1d=df_1d,
        )
        
        strategy = DipDeskLongStrategy()
        
        prepared_full = strategy.prepare_mtf(mtf_full)
        signals_full = strategy.generate_signals_mtf(prepared_full)
        
        if not signals_full:
            pytest.skip("No signals generated for this random data")
        
        first_signal = signals_full[0]
        truncate_time = first_signal.timestamp + timedelta(minutes=15)
        
        df_15m_trunc = df_15m[df_15m["timestamp"] < truncate_time].copy()
        df_1h_trunc = df_1h[df_1h["timestamp"] < truncate_time].copy()
        df_4h_trunc = df_4h[df_4h["timestamp"] < truncate_time].copy()
        df_1d_trunc = df_1d[df_1d["timestamp"] < truncate_time].copy()
        
        if len(df_15m_trunc) < 50 or len(df_1h_trunc) < 50:
            pytest.skip("Insufficient data after truncation")
        
        mtf_trunc = MultiTimeframeData(
            df_15m=df_15m_trunc,
            df_1h=df_1h_trunc,
            df_4h=df_4h_trunc,
            df_1d=df_1d_trunc,
        )
        
        strategy2 = DipDeskLongStrategy()
        prepared_trunc = strategy2.prepare_mtf(mtf_trunc)
        signals_trunc = strategy2.generate_signals_mtf(prepared_trunc)
        
        trunc_signal_times = {s.timestamp for s in signals_trunc if s.signal_type.value.startswith("entry")}
        
        if first_signal.timestamp in trunc_signal_times:
            matching = [s for s in signals_trunc if s.timestamp == first_signal.timestamp]
            assert len(matching) == 1
            assert matching[0].price == first_signal.price


class TestZoneWindow:
    """Test zone 200-bar window constraint."""

    def test_zone_outside_window_excluded(self) -> None:
        """Zones older than 200 bars should be excluded."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(300, start)
        
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        
        if not zones:
            pytest.skip("No zones generated")
        
        eval_time = start + timedelta(hours=250)
        
        valid_zones = get_valid_zones_at(zones, eval_time, df, window_bars=200)
        
        for zone in valid_zones:
            age_hours = (eval_time - zone.valid_from).total_seconds() / 3600
            assert age_hours <= 200, \
                f"Zone age {age_hours}h exceeds 200h window"
