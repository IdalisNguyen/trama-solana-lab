"""Entry mode, retest expiry and recheck-on-entry tests for Dip Desk."""

from datetime import datetime

import pytest

from lab.indicators.zones import FVGZone, ZoneSide, ZoneType
from lab.strategy import DipDeskLongStrategy, DipDeskShortStrategy, MultiTimeframeData
from lab.strategy.base import SignalType
from lab.strategy.dip_desk import DipDeskParams, PendingFvg, advance_fvg_retest
from tests.test_no_lookahead import make_signal_producing_mtf

# Fixture timeline (15m bars, close times, 2026-01-10 UTC):
#   03:45 signal bar (R1+R2+R3 true)       -> immediate entry here, close 108.5 (long)
#   04:00 bar after signal                  -> price still in the old regime
#   04:15 away bar, closes above the zone   -> pending.left becomes True
#   04:30 retest bar, low back in zone      -> retest entry here, close 107.0 (long)
# The retest bar is 3 bars after the signal bar (the 04:00 bar sits in between).
LONG_LOOSE = dict(
    dip_band_min_pct=1.0, dip_band_max_pct=15.0, knife_filter_pct=-50.0,
    cooldown_hours=0, zone_reuse_days=0,
)
SHORT_LOOSE = dict(rally_min_pct=1.0, cooldown_hours=0, zone_reuse_days=0)


def _entries(strategy, mtf):
    signals = strategy.generate_signals_mtf(strategy.prepare_mtf(mtf))
    return [s for s in signals if s.signal_type in (SignalType.ENTRY_LONG, SignalType.ENTRY_SHORT)]


def _mirror(mtf: MultiTimeframeData, k: float = 200.0) -> MultiTimeframeData:
    """Flip prices around k so the long fixture becomes a short fixture."""
    def flip(df):
        d = df.copy()
        o, h, l, c = d["open"], d["high"], d["low"], d["close"]
        d["open"], d["close"], d["high"], d["low"] = k - o, k - c, k - l, k - h
        return d
    return MultiTimeframeData(flip(mtf.df_15m), flip(mtf.df_1h), flip(mtf.df_4h), flip(mtf.df_1d))


def test_defaults_are_the_validated_entry_mode() -> None:
    p = DipDeskParams()
    assert p.long_entry_mode == "immediate" and p.short_entry_mode == "immediate"
    assert p.long_retest_expiry_bars == 0 and p.short_retest_expiry_bars == 0
    assert p.long_recheck_on_entry is False and p.short_recheck_on_entry is False


def test_long_immediate_enters_on_the_signal_bar() -> None:
    entries = _entries(DipDeskLongStrategy(**LONG_LOOSE), make_signal_producing_mtf())
    assert [e.timestamp for e in entries] == [datetime(2026, 1, 10, 3, 45)]
    assert float(entries[0].price) == 108.5
    assert entries[0].metadata["armed_at"] == "2026-01-10T03:45:00"


def test_long_retest_enters_on_the_retest_bar() -> None:
    entries = _entries(DipDeskLongStrategy(long_entry_mode="retest", **LONG_LOOSE), make_signal_producing_mtf())
    assert [e.timestamp for e in entries] == [datetime(2026, 1, 10, 4, 30)]
    assert float(entries[0].price) == 107.0
    assert entries[0].metadata["armed_at"] == "2026-01-10T03:45:00"


def test_long_retest_expiry_counts_bars_since_arming() -> None:
    mtf = make_signal_producing_mtf()
    kw = dict(long_entry_mode="retest", **LONG_LOOSE)
    # retest bar is 3 bars after the signal bar: expiry 3 still enters, expiry 2 drops it
    assert _entries(DipDeskLongStrategy(long_retest_expiry_bars=3, **kw), mtf)[0].timestamp == datetime(2026, 1, 10, 4, 30)
    assert _entries(DipDeskLongStrategy(long_retest_expiry_bars=2, **kw), mtf) == []


def test_long_recheck_blocks_an_entry_outside_the_dip_band() -> None:
    mtf = make_signal_producing_mtf()
    # signal bar is 1.36% below the 7d high (inside 1-2%), retest bar is 2.73% below (outside)
    kw = dict(long_entry_mode="retest", long_retest_expiry_bars=3, **{**LONG_LOOSE, "dip_band_max_pct": 2.0})
    assert len(_entries(DipDeskLongStrategy(long_recheck_on_entry=False, **kw), mtf)) == 1
    assert _entries(DipDeskLongStrategy(long_recheck_on_entry=True, **kw), mtf) == []


def test_long_recheck_allows_an_entry_inside_the_dip_band() -> None:
    entries = _entries(
        DipDeskLongStrategy(long_entry_mode="retest", long_retest_expiry_bars=3, long_recheck_on_entry=True, **LONG_LOOSE),
        make_signal_producing_mtf(),
    )
    assert [e.timestamp for e in entries] == [datetime(2026, 1, 10, 4, 30)]


def test_short_modes_on_the_mirrored_fixture() -> None:
    mtf = _mirror(make_signal_producing_mtf())
    imm = _entries(DipDeskShortStrategy(**SHORT_LOOSE), mtf)
    assert [(e.timestamp, float(e.price)) for e in imm] == [(datetime(2026, 1, 10, 3, 45), 91.5)]
    kw = dict(short_entry_mode="retest", **SHORT_LOOSE)
    ret = _entries(DipDeskShortStrategy(**kw), mtf)
    assert [(e.timestamp, float(e.price)) for e in ret] == [(datetime(2026, 1, 10, 4, 30), 93.0)]
    assert len(_entries(DipDeskShortStrategy(short_retest_expiry_bars=3, **kw), mtf)) == 1
    assert _entries(DipDeskShortStrategy(short_retest_expiry_bars=2, **kw), mtf) == []
    assert len(_entries(DipDeskShortStrategy(short_retest_expiry_bars=3, short_recheck_on_entry=True, **kw), mtf)) == 1


def _zone(side: ZoneSide) -> FVGZone:
    return FVGZone(100.0, 110.0, ZoneType.FVG, side, datetime(2026, 1, 1))


@pytest.mark.parametrize("bar_index,expected", [(14, "enter"), (15, "drop")])
def test_advance_fvg_retest_expires_after_n_bars(bar_index: int, expected: str) -> None:
    pending = PendingFvg(_zone(ZoneSide.SHORT), datetime(2026, 1, 2), left=True, armed_index=10)
    assert advance_fvg_retest(
        pending, close=104, high=106, low=100, is_bullish=False, is_bearish=True,
        zone_alive=True, bar_index=bar_index, expiry_bars=4,
    ) == expected


def test_advance_fvg_retest_zero_expiry_never_expires() -> None:
    pending = PendingFvg(_zone(ZoneSide.SHORT), datetime(2026, 1, 2), left=True, armed_index=10)
    assert advance_fvg_retest(
        pending, close=104, high=106, low=100, is_bullish=False, is_bearish=True,
        zone_alive=True, bar_index=10_000, expiry_bars=0,
    ) == "enter"
