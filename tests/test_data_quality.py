"""Tests for bad-tick cleaning of onchain candles."""

import pandas as pd
import pytest

from lab.data_quality import clean_bad_ticks


def _frame(closes, highs=None, lows=None, opens=None):
    n = len(closes)
    opens = opens if opens is not None else closes
    return pd.DataFrame({
        "timestamp": pd.date_range("2026-12-01", periods=n, freq="15min"),
        "open": opens,
        "high": highs if highs is not None else [max(o, c) for o, c in zip(opens, closes, strict=True)],
        "low": lows if lows is not None else [min(o, c) for o, c in zip(opens, closes, strict=True)],
        "close": closes,
        "volume": [100.0] * n,
    })


def test_up_spike_close_is_replaced():
    # Shape of MU/USDC on 2026-12-08: one close ~5,000x, next bar opens there.
    closes = [690.0, 691.0, 3_577_304.0, 687.0, 688.0, 689.0]
    opens = [690.0, 690.0, 691.0, 3_577_304.0, 687.0, 688.0]
    df = _frame(closes, opens=opens)

    out, changed = clean_bad_ticks(df)

    assert changed == 2
    assert out["close"].max() < 700
    assert out["open"].max() < 700
    assert out["high"].max() < 700


def test_down_spike_to_near_zero_is_replaced():
    closes = [1.0, 1.01, 0.002, 1.02, 1.0, 0.99]
    df = _frame(closes)

    out, changed = clean_bad_ticks(df)

    assert changed == 1
    assert out["low"].min() > 0.9
    assert out.loc[2, "close"] == pytest.approx(1.0, rel=0.05)


def test_wick_only_spike_is_replaced():
    closes = [10.0, 10.1, 10.0, 10.2, 10.1]
    highs = [10.1, 10.2, 900.0, 10.3, 10.2]
    df = _frame(closes, highs=highs)

    out, changed = clean_bad_ticks(df)

    assert changed == 1
    assert out.loc[2, "high"] == pytest.approx(10.1, rel=0.02)
    assert (out["high"] >= out[["open", "close"]].max(axis=1)).all()
    assert (out["low"] <= out[["open", "close"]].min(axis=1)).all()


def test_real_moves_are_kept():
    # A 40% drop that stays down, and a 2x pump that holds, are real moves.
    closes = [100.0, 99.0, 60.0, 59.0, 58.0, 116.0, 118.0, 117.0]
    df = _frame(closes)

    out, changed = clean_bad_ticks(df)

    assert changed == 0
    pd.testing.assert_frame_equal(out, df)


def test_input_is_not_modified():
    closes = [5.0, 5.0, 5000.0, 5.0, 5.0]
    df = _frame(closes)
    before = df.copy()

    clean_bad_ticks(df)

    pd.testing.assert_frame_equal(df, before)


def test_short_frame_is_returned_as_is():
    df = _frame([1.0, 1000.0])
    out, changed = clean_bad_ticks(df)
    assert changed == 0
    assert out is df


def test_ratio_must_be_above_one():
    with pytest.raises(ValueError):
        clean_bad_ticks(_frame([1.0, 1.0, 1.0]), max_ratio=1.0)
