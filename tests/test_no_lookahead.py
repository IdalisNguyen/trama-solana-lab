"""
No-lookahead regression tests.

Signals generated at time T must be identical when data is truncated at T.
This ensures the strategy doesn't use future data.
"""

import numpy as np
import pandas as pd
import pytest
from datetime import datetime, timedelta

from lab.indicators.zones import (
    ZoneSide,
    ZoneType,
    FVGZone,
    detect_fvg_zones_pit,
    get_valid_zones_at,
)
from lab.strategy import DipDeskLongStrategy, MultiTimeframeData
from lab.strategy.base import SignalType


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


def make_signal_producing_mtf() -> MultiTimeframeData:
    """
    Construct multi-timeframe data that produces at least one Dip Desk Long signal.

    Design:
    - ~200 closed 1h bars so hi7/lo7/vwap/atr are available
    - Early bullish FVG that stays valid
    - Near the end: price dips 3-5% below 7d high into the zone
    - 15m closes reclaim above 1h VWAP after being below
    """
    start = datetime(2026, 1, 1, 0, 0)
    n_1h = 220

    closes_1h = np.full(n_1h, 100.0)
    highs_1h = np.full(n_1h, 101.0)
    lows_1h = np.full(n_1h, 99.0)
    opens_1h = np.full(n_1h, 100.0)
    vols_1h = np.full(n_1h, 50_000.0)

    # Build a gentle uptrend so hi7 sits near 110
    for i in range(n_1h):
        base = 100.0 + min(i, 180) * 0.05
        opens_1h[i] = base
        closes_1h[i] = base + 0.2
        highs_1h[i] = base + 0.8
        lows_1h[i] = base - 0.5

    # Bullish FVG at bar 190: c1.high=102, c3.low=105 → zone [102, 105]
    i_fvg = 190
    opens_1h[i_fvg - 2] = 100.0
    highs_1h[i_fvg - 2] = 102.0
    lows_1h[i_fvg - 2] = 99.0
    closes_1h[i_fvg - 2] = 101.0

    opens_1h[i_fvg - 1] = 101.0
    highs_1h[i_fvg - 1] = 104.0
    lows_1h[i_fvg - 1] = 100.5
    closes_1h[i_fvg - 1] = 103.5

    opens_1h[i_fvg] = 105.0
    highs_1h[i_fvg] = 108.0
    lows_1h[i_fvg] = 105.0
    closes_1h[i_fvg] = 107.0

    # After FVG, push hi7 up then dip into zone (~4% below hi7)
    for i in range(i_fvg + 1, n_1h - 5):
        opens_1h[i] = 108.0
        highs_1h[i] = 110.0
        lows_1h[i] = 107.0
        closes_1h[i] = 109.0

    # Final 1h bars: close ~105.6 → (110-105.6)/110 = 4% dip
    for i in range(n_1h - 5, n_1h):
        opens_1h[i] = 106.0
        highs_1h[i] = 107.0
        lows_1h[i] = 104.5
        closes_1h[i] = 105.6
        vols_1h[i] = 80_000.0

    df_1h = pd.DataFrame({
        "timestamp": [start + timedelta(hours=i) for i in range(n_1h)],
        "open": opens_1h,
        "high": highs_1h,
        "low": lows_1h,
        "close": closes_1h,
        "volume": vols_1h,
    })

    # 15m: 4 bars per hour
    n_15m = n_1h * 4
    ts_15m = [start + timedelta(minutes=15 * i) for i in range(n_15m)]
    closes_15m = np.full(n_15m, 105.6)
    opens_15m = np.full(n_15m, 105.5)
    highs_15m = np.full(n_15m, 106.0)
    lows_15m = np.full(n_15m, 105.0)
    vols_15m = np.full(n_15m, 10_000.0)

    # Align 15m closes with 1h path roughly
    for i in range(n_15m):
        h_idx = min(i // 4, n_1h - 1)
        closes_15m[i] = closes_1h[h_idx]
        opens_15m[i] = opens_1h[h_idx]
        highs_15m[i] = highs_1h[h_idx]
        lows_15m[i] = lows_1h[h_idx]

    # Near the end: bars below VWAP then reclaim above with bullish candle into zone
    # VWAP24 on 1h after the dip regime will be around ~108; use close 105.6 which is below.
    # For reclaim we need current close > vwap. So bump last close above expected vwap.
    # After the high regime, vwap24 will be high; dip closes are below.
    # Set last few 15m: first below a synthetic reclaim level, last above.
    reclaim_idx = n_15m - 2
    for j in range(reclaim_idx - 4, reclaim_idx):
        opens_15m[j] = 104.0
        closes_15m[j] = 103.5  # below typical vwap
        highs_15m[j] = 104.5
        lows_15m[j] = 103.0

    # Close must exceed 1h VWAP (~108) for reclaim, while staying in dip band vs hi7=110
    opens_15m[reclaim_idx] = 104.0
    closes_15m[reclaim_idx] = 108.5
    highs_15m[reclaim_idx] = 109.0
    lows_15m[reclaim_idx] = 103.8

    # The reclaim is only the signal. Price then closes above the gap and retests it.
    extra_open = ts_15m[-1] + timedelta(minutes=15)
    ts_15m.extend([extra_open, extra_open + timedelta(minutes=15), extra_open + timedelta(minutes=30)])
    opens_15m = np.append(opens_15m, [109.0, 105.0, 120.0])
    closes_15m = np.append(closes_15m, [112.0, 107.0, 121.0])
    highs_15m = np.append(highs_15m, [112.5, 108.2, 122.0])
    lows_15m = np.append(lows_15m, [108.8, 104.0, 119.0])
    vols_15m = np.append(vols_15m, [10_000.0, 10_000.0, 10_000.0])

    df_15m = pd.DataFrame({
        "timestamp": ts_15m,
        "open": opens_15m,
        "high": highs_15m,
        "low": lows_15m,
        "close": closes_15m,
        "volume": vols_15m,
    })

    n_4h = max(n_1h // 4, 60)
    df_4h = pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * i) for i in range(n_4h)],
        "open": [100.0 + i * 0.1 for i in range(n_4h)],
        "high": [101.0 + i * 0.1 for i in range(n_4h)],
        "low": [99.0 + i * 0.1 for i in range(n_4h)],
        "close": [100.5 + i * 0.1 for i in range(n_4h)],
        "volume": [200_000.0] * n_4h,
    })

    n_1d = max(n_1h // 24, 20)
    df_1d = pd.DataFrame({
        "timestamp": [start + timedelta(days=i) for i in range(n_1d)],
        "open": [100.0 + i * 0.3 for i in range(n_1d)],
        "high": [102.0 + i * 0.3 for i in range(n_1d)],
        "low": [98.0 + i * 0.3 for i in range(n_1d)],
        "close": [101.0 + i * 0.3 for i in range(n_1d)],
        "volume": [1_000_000.0] * n_1d,
    })

    return MultiTimeframeData(
        df_15m=df_15m,
        df_1h=df_1h,
        df_4h=df_4h,
        df_1d=df_1d,
    )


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
            assert zone.valid_from == expected_valid_from

    def test_zone_not_valid_before_formation(self) -> None:
        """Zone should not be valid at timestamps before it formed."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(100, start)

        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)

        if zones:
            zone = zones[0]
            before_formation = zone.valid_from - timedelta(hours=1)
            valid_zones = get_valid_zones_at([zone], before_formation, df)
            assert zone not in valid_zones

    def test_zone_valid_at_formation_time(self) -> None:
        """Zone should be valid at its formation time."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(100, start)

        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)

        if zones:
            zone = zones[0]
            valid_zones = get_valid_zones_at([zone], zone.valid_from, df)
            assert zone in valid_zones

    def test_zone_invalid_after_invalidation(self) -> None:
        """Zone should not be valid after invalidation."""
        df = pd.DataFrame({
            "timestamp": [datetime(2026, 1, 1, i, 0) for i in range(10)],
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
                assert zone not in valid_zones


class TestZoneWindowByBarIndex:
    """Window must use creation bar_index, not IFVG flip time."""

    def test_window_uses_bar_index_not_valid_from(self) -> None:
        """Old IFVG that recently flipped must be excluded by bar_index window."""
        start = datetime(2026, 1, 1, 0, 0)
        n = 250
        df = pd.DataFrame({
            "timestamp": [start + timedelta(hours=i) for i in range(n)],
            "open": [100.0] * n,
            "high": [101.0] * n,
            "low": [99.0] * n,
            "close": [100.0] * n,
            "volume": [1000.0] * n,
        })

        # IFVG created at bar 10, flipped recently at end
        old_ifvg = FVGZone(
            lo=98.0,
            hi=99.5,
            zone_type=ZoneType.IFVG,
            side=ZoneSide.LONG,
            valid_from=start + timedelta(hours=240),  # recent flip
            invalid_from=None,
            bar_index=10,  # created long ago
            flip_time=start + timedelta(hours=240),
        )

        eval_time = start + timedelta(hours=245)
        valid = get_valid_zones_at([old_ifvg], eval_time, df, window_bars=200)

        assert old_ifvg not in valid, \
            "IFVG with old bar_index must be excluded even if flip is recent"

    def test_zone_inside_window_by_bar_index(self) -> None:
        """Zones with bar_index inside the 200-bar window remain."""
        start = datetime(2026, 1, 1, 0, 0)
        df = make_1h_df(250, start)
        zones = detect_fvg_zones_pit(df, ZoneSide.LONG)
        if not zones:
            pytest.skip("No zones generated")

        eval_time = start + timedelta(hours=249)
        valid = get_valid_zones_at(zones, eval_time, df, window_bars=200)

        closed = df[df["timestamp"] + pd.Timedelta(hours=1) <= eval_time]
        current_bar = len(closed) - 1
        min_bar = max(0, current_bar - 200 + 1)

        for zone in valid:
            assert zone.bar_index >= min_bar


class TestNoLookahead:
    """Test that signals don't change when data is truncated."""

    def test_truncated_data_same_signal(self) -> None:
        """
        Signal at time T should be the same whether we have data up to T
        or data up to T+N.
        """
        mtf_full = make_signal_producing_mtf()

        strategy = DipDeskLongStrategy(
            dip_band_min_pct=1.0,
            dip_band_max_pct=15.0,
            knife_filter_pct=-50.0,
            cooldown_hours=0,
            zone_reuse_days=0,
        )

        prepared_full = strategy.prepare_mtf(mtf_full)
        signals_full = strategy.generate_signals_mtf(prepared_full)

        entries = [s for s in signals_full if s.signal_type == SignalType.ENTRY_LONG]
        assert len(entries) >= 1, (
            "Constructed fixture must produce at least one long entry; "
            f"got {len(signals_full)} total signals"
        )

        first_signal = entries[0]
        truncate_time = first_signal.timestamp + timedelta(minutes=15)

        df_15m = mtf_full.df_15m
        df_1h = mtf_full.df_1h
        df_4h = mtf_full.df_4h
        df_1d = mtf_full.df_1d

        mtf_trunc = MultiTimeframeData(
            df_15m=df_15m[df_15m["timestamp"] < truncate_time].copy(),
            df_1h=df_1h[df_1h["timestamp"] < truncate_time].copy(),
            df_4h=df_4h[df_4h["timestamp"] < truncate_time].copy(),
            df_1d=df_1d[df_1d["timestamp"] < truncate_time].copy(),
        )

        strategy2 = DipDeskLongStrategy(
            dip_band_min_pct=1.0,
            dip_band_max_pct=15.0,
            knife_filter_pct=-50.0,
            cooldown_hours=0,
            zone_reuse_days=0,
        )
        prepared_trunc = strategy2.prepare_mtf(mtf_trunc)
        signals_trunc = strategy2.generate_signals_mtf(prepared_trunc)

        trunc_entries = [
            s for s in signals_trunc if s.signal_type == SignalType.ENTRY_LONG
        ]
        trunc_times = {s.timestamp for s in trunc_entries}

        assert first_signal.timestamp in trunc_times, (
            f"Entry at {first_signal.timestamp} missing after truncation"
        )
        matching = [s for s in trunc_entries if s.timestamp == first_signal.timestamp]
        assert len(matching) == 1
        assert matching[0].price == first_signal.price
        assert matching[0].stop_loss == first_signal.stop_loss
