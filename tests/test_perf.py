"""Performance regression tests for Dip Desk indicators/strategy."""

import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from lab.indicators.core import higher_low, lower_high, pivot_high_fractal, pivot_low_fractal
from lab.strategy import DipDeskLongStrategy, MultiTimeframeData


def _make_mtf(n_15m: int, seed: int = 0) -> MultiTimeframeData:
    """Synthetic MTF data sized like a real pool."""
    rng = np.random.default_rng(seed)
    start = datetime(2025, 1, 1, 0, 0)

    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n_15m)))
    df_15m = pd.DataFrame({
        "timestamp": [start + timedelta(minutes=15 * i) for i in range(n_15m)],
        "open": close * (1 + rng.normal(0, 0.0005, n_15m)),
        "high": close * (1 + np.abs(rng.normal(0, 0.002, n_15m))),
        "low": close * (1 - np.abs(rng.normal(0, 0.002, n_15m))),
        "close": close,
        "volume": rng.uniform(5_000, 50_000, n_15m),
    })
    df_15m["high"] = df_15m[["open", "close", "high"]].max(axis=1)
    df_15m["low"] = df_15m[["open", "close", "low"]].min(axis=1)

    n_1h = n_15m // 4
    close_1h = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, n_1h)))
    df_1h = pd.DataFrame({
        "timestamp": [start + timedelta(hours=i) for i in range(n_1h)],
        "open": close_1h * (1 + rng.normal(0, 0.001, n_1h)),
        "high": close_1h * (1 + np.abs(rng.normal(0, 0.003, n_1h))),
        "low": close_1h * (1 - np.abs(rng.normal(0, 0.003, n_1h))),
        "close": close_1h,
        "volume": rng.uniform(20_000, 200_000, n_1h),
    })
    df_1h["high"] = df_1h[["open", "close", "high"]].max(axis=1)
    df_1h["low"] = df_1h[["open", "close", "low"]].min(axis=1)

    n_4h = max(n_1h // 4, 50)
    close_4h = 100 * np.exp(np.cumsum(rng.normal(0, 0.008, n_4h)))
    df_4h = pd.DataFrame({
        "timestamp": [start + timedelta(hours=4 * i) for i in range(n_4h)],
        "open": close_4h,
        "high": close_4h * 1.01,
        "low": close_4h * 0.99,
        "close": close_4h,
        "volume": rng.uniform(50_000, 500_000, n_4h),
    })

    n_1d = max(n_1h // 24, 20)
    close_1d = 100 * np.exp(np.cumsum(rng.normal(0, 0.015, n_1d)))
    df_1d = pd.DataFrame({
        "timestamp": [start + timedelta(days=i) for i in range(n_1d)],
        "open": close_1d,
        "high": close_1d * 1.02,
        "low": close_1d * 0.98,
        "close": close_1d,
        "volume": rng.uniform(200_000, 2_000_000, n_1d),
    })

    return MultiTimeframeData(df_15m=df_15m, df_1h=df_1h, df_4h=df_4h, df_1d=df_1d)


class TestPivotPatternPerf:
    """higher_low / lower_high must be O(n), not O(n^3)."""

    def test_higher_low_10k_bars_under_1s(self) -> None:
        n = 10_000
        close = pd.Series(np.linspace(100, 110, n) + np.sin(np.linspace(0, 40, n)))
        pivots = pivot_low_fractal(close - 1, left_bars=2, right_bars=2)

        t0 = time.perf_counter()
        result = higher_low(close, pivots, right_bars=2)
        elapsed = time.perf_counter() - t0

        assert len(result) == n
        assert elapsed < 1.0, f"higher_low on {n} bars took {elapsed:.2f}s (want <1s)"

    def test_lower_high_10k_bars_under_1s(self) -> None:
        n = 10_000
        close = pd.Series(np.linspace(110, 100, n) + np.sin(np.linspace(0, 40, n)))
        pivots = pivot_high_fractal(close + 1, left_bars=2, right_bars=2)

        t0 = time.perf_counter()
        result = lower_high(close, pivots, right_bars=2)
        elapsed = time.perf_counter() - t0

        assert len(result) == n
        assert elapsed < 1.0, f"lower_high on {n} bars took {elapsed:.2f}s (want <1s)"


class TestDipDeskPerf:
    """Full prepare+signal path must finish a large pool quickly."""

    def test_prepare_and_signals_40k_under_60s(self) -> None:
        """Target: ~40k 15m bars well under a minute."""
        mtf = _make_mtf(40_000)
        strategy = DipDeskLongStrategy()

        t0 = time.perf_counter()
        prepared = strategy.prepare_mtf(mtf)
        t_prep = time.perf_counter()
        signals = strategy.generate_signals_mtf(prepared)
        t_end = time.perf_counter()

        prep_s = t_prep - t0
        gen_s = t_end - t_prep
        total_s = t_end - t0

        assert prep_s < 20.0, f"prepare_mtf took {prep_s:.1f}s (want <20s)"
        assert total_s < 60.0, (
            f"full path took {total_s:.1f}s "
            f"(prepare={prep_s:.1f}s, signals={gen_s:.1f}s, signals={len(signals)})"
        )
