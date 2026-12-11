"""The pinned universe file and the fixed backtest window."""

from datetime import date, datetime

import pandas as pd

from lab.pinned import (
    DEFAULT_FROM,
    DEFAULT_TO,
    clip_frame,
    read_pinned_addresses,
    window_bounds,
)


def test_pinned_file_has_unique_addresses() -> None:
    addresses = read_pinned_addresses()
    assert len(addresses) == 21
    assert len(set(addresses)) == 21
    assert all(len(address) > 30 for address in addresses)


def test_window_is_half_open_utc_days() -> None:
    start_at, end_at = window_bounds(DEFAULT_FROM, DEFAULT_TO)
    assert start_at == datetime(2026, 5, 1)
    assert end_at == datetime(2026, 12, 11)
    assert DEFAULT_FROM == date(2026, 5, 1)
    assert DEFAULT_TO == date(2026, 12, 10)


def test_clip_frame_drops_bars_outside_the_window() -> None:
    df = pd.DataFrame({
        "timestamp": [
            datetime(2026, 4, 30, 23, 45),
            datetime(2026, 5, 1, 0, 0),
            datetime(2026, 12, 10, 23, 45),
            datetime(2026, 12, 11, 0, 0),
        ],
        "close": [1, 2, 3, 4],
    })
    clipped = clip_frame(df, date(2026, 5, 1), date(2026, 12, 10))
    assert list(clipped["close"]) == [2, 3]
