"""The short trailing stop used by both the backtest and the dashboard."""

from datetime import datetime

from lab.strategy.dip_desk import ShortTrailState, advance_short_trail, manual_release_due, replay_short_trail

ENTRY = 100.0
RISK = 10.0
INITIAL_STOP = 110.0


def test_stop_stays_put_before_one_r() -> None:
    state = replay_short_trail(
        [(109.0, 95.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
    )

    assert state.stop == INITIAL_STOP
    assert state.trailing is False
    assert state.best_r == 0.5


def test_one_r_moves_the_stop_to_breakeven() -> None:
    state = replay_short_trail(
        [(109.0, 90.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
    )

    assert state.stop == ENTRY
    assert state.trailing is True
    assert state.best_r == 1.0


def test_trail_stays_one_r_behind_the_best_low() -> None:
    state = replay_short_trail(
        [(105.0, 80.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
    )

    assert state.stop == 90.0
    assert state.best_r == 2.0


def test_stop_only_tightens() -> None:
    state = replay_short_trail(
        [(105.0, 80.0), (95.0, 88.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
    )

    assert state.stop == 90.0
    assert state.best_r == 2.0


def test_a_stop_hit_does_not_trail_on_the_same_bar() -> None:
    state, stopped = advance_short_trail(
        ShortTrailState(INITIAL_STOP, 0.0, False),
        entry=ENTRY,
        risk=RISK,
        high=INITIAL_STOP,
        low=70.0,
    )

    assert stopped is True
    assert state.stop == INITIAL_STOP
    assert state.trailing is False
    assert state.best_r == 0.0


def test_replay_stops_on_the_bar_that_hits() -> None:
    state = replay_short_trail(
        [(109.0, 90.0), (ENTRY, 70.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
    )

    assert state.stop == ENTRY
    assert state.best_r == 1.0
    assert state.trailing is True


def test_custom_trail_thresholds_are_honored() -> None:
    state = replay_short_trail(
        [(105.0, 80.0)],
        entry=ENTRY,
        initial_stop=INITIAL_STOP,
        risk=RISK,
        trail_at_r=2.0,
        trail_gap_r=0.5,
    )

    assert state.best_r == 2.0
    assert state.stop == 85.0
    assert state.trailing is True


def test_a_paper_close_waits_until_the_close_time() -> None:
    entry = datetime(2026, 12, 10, 2, 0)
    closed = datetime(2026, 12, 10, 8, 0)
    releases = {entry: closed}

    assert manual_release_due(entry, datetime(2026, 12, 10, 3, 0), releases, False) is False
    assert manual_release_due(entry, closed, releases, False) is True
    assert manual_release_due(entry, datetime(2026, 12, 10, 7, 0), releases, True) is True
    assert manual_release_due(entry, closed, None, True) is False
