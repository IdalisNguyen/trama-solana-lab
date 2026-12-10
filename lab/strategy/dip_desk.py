"""
Dip Desk Long (R1) and Dip Desk Short (R2) strategies.

Based on the author's trading rules, re-implemented from scratch for Solana DEX pools.

Entry rules are evaluated on closed 15m candles.
Entry price = that 15m close.

Multi-timeframe data required:
- 15m: triggers, exits, pivots
- 1h: zones, VWAP24, 7-day range, ATR14, 24h move
- 4h: EMA50 (short filter)
- 1d: EMA20 (short filter)

Design decisions for DEX port (documented in README):
- Daily candles use UTC (not exchange's 16:00 UTC day)
- VWAP uses USD volume from Coingecko
- Gaps forward-filled with zero volume
- Short positions are paper-only (spot DEX cannot short)
- Zone dedup uses relative precision (not 4 decimals)

CRITICAL: All zones and indicators are point-in-time:
- Zones have valid_from/invalid_from timestamps
- HTF indicators only use bars that have CLOSED before the signal time
- Pivots require right_bars confirmation
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import numpy as np
import pandas as pd

from lab.indicators import (
    ZoneSide,
    atr,
    check_zone_touch,
    detect_fvg_zones_pit,
    ema,
    get_valid_zones_at,
    higher_low,
    lower_high,
    move_24h,
    pick_zone,
    pivot_high_fractal,
    pivot_low_fractal,
    range_7d,
    vwap_rolling,
)
from lab.strategy.base import BaseStrategy, SignalType, TradeSignal


@dataclass
class DipDeskParams:
    """
    Parameters for Dip Desk strategies.

    Defaults are from the original spec.
    """

    dip_band_min_pct: float = 3.0
    dip_band_max_pct: float = 5.0

    rally_min_pct: float = 3.0

    knife_filter_pct: float = -2.0

    atr_stop_multiplier: float = 2.0

    zone_stop_buffer_pct: float = 0.001

    target_r_multiple: float = 2.0

    trail_at_r: float = 1.0
    trail_gap_r: float = 1.0

    max_hold_days: int = 5

    cooldown_hours: int = 6

    zone_reuse_days: int = 14

    zone_window_bars: int = 200

    touch_window_bars: int = 4

    pivot_left_bars: int = 2
    pivot_right_bars: int = 2

    vwap_lookback_bars: int = 4

    range_7d_bars: int = 168
    vwap_period: int = 24
    atr_period: int = 14
    ema_4h_period: int = 50
    ema_1d_period: int = 20

    max_gap_pct: float = 10.0

    # Entry mode per side: "immediate" enters on the signal bar close (old rule),
    # "retest" arms on the signal bar and enters on a later retest of the FVG.
    long_entry_mode: str = "immediate"
    short_entry_mode: str = "immediate"
    # Retest only: drop the pending setup when more than this many 15m bars have
    # passed since arming. 0 = no expiry.
    long_retest_expiry_bars: int = 0
    short_retest_expiry_bars: int = 0
    # Retest only: on the entry bar, re-check R1 (+ knife filter for long,
    # + 4h EMA50 and 1d EMA20 for short) using data closed at that bar.
    long_recheck_on_entry: bool = False
    short_recheck_on_entry: bool = False


@dataclass
class MultiTimeframeData:
    """Container for multi-timeframe OHLCV data."""

    df_15m: pd.DataFrame
    df_1h: pd.DataFrame
    df_4h: pd.DataFrame
    df_1d: pd.DataFrame

    def validate(self) -> bool:
        """Check all required columns exist."""
        required = {"timestamp", "open", "high", "low", "close", "volume"}
        for name, df in [
            ("15m", self.df_15m),
            ("1h", self.df_1h),
            ("4h", self.df_4h),
            ("1d", self.df_1d),
        ]:
            missing = required - set(df.columns)
            if missing:
                raise ValueError(f"{name} data missing columns: {missing}")
        return True


@dataclass(frozen=True)
class ShortTrailState:
    """Open short stop after replaying closed 15m bars."""

    stop: float
    best_r: float
    trailing: bool


def advance_short_trail(
    state: ShortTrailState,
    *,
    entry: float,
    risk: float,
    high: float,
    low: float,
    trail_at_r: float = 1.0,
    trail_gap_r: float = 1.0,
) -> tuple[ShortTrailState, bool]:
    """Apply one closed bar to an open Dip Desk short.

    The current stop is tested before it can move. A bar that trades through
    the stop exits there and does not trail on that same bar. After price has
    reached ``trail_at_r``, the stop moves to ``entry - (best_r - trail_gap_r) * risk``
    and only tightens.
    """
    if high >= state.stop:
        return state, True

    best_r = max(state.best_r, (entry - low) / risk)
    stop = state.stop
    trailing = state.trailing
    if best_r >= trail_at_r:
        new_stop = entry - (best_r - trail_gap_r) * risk
        if new_stop < stop:
            stop = new_stop
            trailing = True
    return ShortTrailState(stop, best_r, trailing), False


def replay_short_trail(
    bars: Iterable[tuple[float, float]],
    *,
    entry: float,
    initial_stop: float,
    risk: float,
    trail_at_r: float = 1.0,
    trail_gap_r: float = 1.0,
) -> ShortTrailState:
    """Replay post-entry ``(high, low)`` bars and return the stop still in force."""
    state = ShortTrailState(initial_stop, 0.0, False)
    for high, low in bars:
        state, stopped = advance_short_trail(
            state,
            entry=entry,
            risk=risk,
            high=high,
            low=low,
            trail_at_r=trail_at_r,
            trail_gap_r=trail_gap_r,
        )
        if stopped:
            break
    return state


def _naive_utc(value: datetime) -> datetime:
    if isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def manual_release_due(
    entry_time: datetime | None,
    bar_close: datetime,
    release_at: dict[datetime, datetime] | None,
    is_last_bar: bool,
) -> bool:
    """True when a paper close should exit this position on this bar."""
    if entry_time is None or not release_at:
        return False
    entry = _naive_utc(entry_time)
    closed_at = None
    for key, moment in release_at.items():
        if abs((_naive_utc(key) - entry).total_seconds()) < 1:
            closed_at = _naive_utc(moment)
            break
    if closed_at is None:
        return False
    return is_last_bar or _naive_utc(bar_close) >= closed_at


@dataclass
class PendingFvg:
    """A setup that touched its FVG and is waiting for a later retest."""

    zone: object
    armed_at: datetime
    left: bool = False
    armed_index: int = 0


def advance_fvg_retest(
    pending: PendingFvg,
    *,
    close: float,
    high: float,
    low: float,
    is_bullish: bool,
    is_bearish: bool,
    zone_alive: bool,
    bar_index: int | None = None,
    expiry_bars: int = 0,
) -> str:
    """Advance a pending FVG. Returns ``enter``, ``wait``, or ``drop``.

    The arming touch is the signal. Entry is a later bar that comes back
    into the same zone after price has closed outside it.
    """
    if not zone_alive:
        return "drop"
    if expiry_bars > 0 and bar_index is not None and bar_index - pending.armed_index > expiry_bars:
        return "drop"
    zone = pending.zone
    if zone.side == ZoneSide.SHORT:
        failed = close > zone.hi
        away = close < zone.lo
    else:
        failed = close < zone.lo
        away = close > zone.hi
    if failed:
        return "drop"
    if pending.left and check_zone_touch(zone, high, low, close, is_bullish, is_bearish):
        return "enter"
    if away:
        pending.left = True
    return "wait"


def _zone_origin_iso(df_1h: pd.DataFrame, zone: object) -> str | None:
    """Open time of the first 1h candle in the gap, two bars before candle 3."""
    index = getattr(zone, "bar_index", None)
    if not isinstance(index, int) or df_1h.empty:
        return None
    origin_index = max(0, index - 2)
    if origin_index >= len(df_1h):
        return None
    raw = df_1h["timestamp"].iloc[origin_index]
    if isinstance(raw, pd.Timestamp):
        raw = raw.to_pydatetime()
    if isinstance(raw, datetime):
        return raw.isoformat()
    return None


def _get_closed_htf_row(
    df_htf: pd.DataFrame,
    ts_15m: datetime,
    tf_hours: int,
) -> pd.Series | None:
    """
    Get the most recent CLOSED HTF bar at the 15m evaluation time.

    A bar is closed when: bar_open_time + tf_duration <= eval_time

    Args:
        df_htf: Higher timeframe DataFrame
        ts_15m: Evaluation time (close time of 15m bar = open + 15min)
        tf_hours: Timeframe duration in hours (1, 4, or 24)

    Returns:
        Most recent closed HTF bar, or None
    """
    if df_htf.empty:
        return None

    closed_mask = df_htf["timestamp"] + pd.Timedelta(hours=tf_hours) <= ts_15m

    closed_df = df_htf[closed_mask]
    if closed_df.empty:
        return None

    return closed_df.iloc[-1]


class HTFIndexer:
    """
    Precomputed mapping from 15m bar index to closed HTF bar index.

    Avoids O(n*m) filtering by using numpy searchsorted once at init.
    """

    def __init__(
        self,
        ts_15m: np.ndarray,
        ts_htf: np.ndarray,
        tf_hours: int,
    ):
        """
        Build index mapping.

        Args:
            ts_15m: 15m timestamp array (numpy datetime64)
            ts_htf: HTF timestamp array (numpy datetime64)
            tf_hours: HTF bar duration in hours
        """
        self.tf_hours = tf_hours
        self.htf_len = len(ts_htf)

        if self.htf_len == 0:
            self.htf_idx_for_15m = np.full(len(ts_15m), -1, dtype=np.int64)
            return

        htf_close_times = ts_htf + np.timedelta64(tf_hours, "h")

        self.htf_idx_for_15m = (
            np.searchsorted(htf_close_times, ts_15m, side="right") - 1
        )

        self.htf_idx_for_15m = np.clip(self.htf_idx_for_15m, -1, self.htf_len - 1)

    def get_idx(self, i_15m: int) -> int:
        """Get HTF bar index for 15m bar index. Returns -1 if no closed bar."""
        return int(self.htf_idx_for_15m[i_15m])


class DipDeskLongStrategy(BaseStrategy):
    """
    Dip Desk Long (R1) Strategy.

    Entry conditions (all must be true):
    - L-r1 (Dip band): 3-5% below 7-day high
    - L-r2 (15m trigger): VWAP reclaim OR higher low
    - L-r3 (Zone): Valid FVG/IFVG zone touch (not pure IFVG)
    - L-knife: 24h move >= -2%

    Exit rules:
    - Stop loss: further of (zone_lo * 0.999) or (P - 2*ATR)
    - Take profit: 2R
    - Max hold: 5 days
    - No break-even move
    """

    def __init__(self, **kwargs: Any):
        self._params = DipDeskParams(**kwargs)

    @property
    def name(self) -> str:
        return "dip_desk_long"

    @property
    def params(self) -> dict[str, Any]:
        return {
            "dip_band_min_pct": self._params.dip_band_min_pct,
            "dip_band_max_pct": self._params.dip_band_max_pct,
            "knife_filter_pct": self._params.knife_filter_pct,
            "atr_stop_multiplier": self._params.atr_stop_multiplier,
            "target_r_multiple": self._params.target_r_multiple,
            "max_hold_days": self._params.max_hold_days,
            "zone_window_bars": self._params.zone_window_bars,
        }

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Prepare 15m DataFrame with indicators.

        Note: This expects 15m data. The strategy requires MTF data
        passed separately to generate_signals_mtf().
        """
        self.validate_dataframe(df)
        return df.copy()

    def prepare_mtf(self, mtf_data: MultiTimeframeData) -> dict[str, pd.DataFrame]:
        """
        Prepare all timeframes with their indicators.

        Returns dict with prepared DataFrames.
        """
        mtf_data.validate()

        df_15m = mtf_data.df_15m.copy()
        df_1h = mtf_data.df_1h.copy()
        df_4h = mtf_data.df_4h.copy()
        df_1d = mtf_data.df_1d.copy()

        df_1h["vwap24"] = vwap_rolling(
            df_1h["high"], df_1h["low"], df_1h["close"], df_1h["volume"],
            period=self._params.vwap_period,
        )
        df_1h["atr14"] = atr(
            df_1h["high"], df_1h["low"], df_1h["close"],
            period=self._params.atr_period,
        )
        hi7, lo7 = range_7d(df_1h["high"], df_1h["low"], bars=self._params.range_7d_bars)
        df_1h["hi7"] = hi7
        df_1h["lo7"] = lo7
        df_1h["move_24h"] = move_24h(df_1h["close"], df_1h["open"], bars=24)

        df_4h["ema50"] = ema(df_4h["close"], self._params.ema_4h_period)

        df_1d["ema20"] = ema(df_1d["close"], self._params.ema_1d_period)

        pivot_lows = pivot_low_fractal(
            df_15m["low"],
            self._params.pivot_left_bars,
            self._params.pivot_right_bars,
        )
        pivot_highs = pivot_high_fractal(
            df_15m["high"],
            self._params.pivot_left_bars,
            self._params.pivot_right_bars,
        )
        df_15m["pivot_low"] = pivot_lows
        df_15m["pivot_high"] = pivot_highs
        df_15m["higher_low"] = higher_low(
            df_15m["close"], pivot_lows,
            right_bars=self._params.pivot_right_bars
        )

        return {
            "15m": df_15m,
            "1h": df_1h,
            "4h": df_4h,
            "1d": df_1d,
        }

    def generate_signals(self, df: pd.DataFrame) -> list[TradeSignal]:
        """
        Generate signals from single timeframe (not recommended).

        Use generate_signals_mtf() with multi-timeframe data instead.
        """
        return []

    def generate_signals_mtf(
        self,
        prepared_data: dict[str, pd.DataFrame],
        release_at: dict[datetime, datetime] | None = None,
    ) -> list[TradeSignal]:
        """
        Generate long entry and exit signals from multi-timeframe data.

        Args:
            prepared_data: Dict from prepare_mtf()

        Returns:
            List of TradeSignal objects
        """
        used_zones: dict[str, datetime] = {}
        last_signal_time: datetime | None = None

        df_15m = prepared_data["15m"]
        df_1h = prepared_data["1h"]

        all_zones = detect_fvg_zones_pit(df_1h, ZoneSide.LONG)

        signals: list[TradeSignal] = []

        in_position = False
        pending: PendingFvg | None = None
        entry_time: datetime | None = None
        stop_loss: float | None = None
        take_profit: float | None = None

        ts_15m_arr = df_15m["timestamp"].values
        ts_15m_close = ts_15m_arr + np.timedelta64(15, "m")

        h1_indexer = HTFIndexer(ts_15m_close, df_1h["timestamp"].values, 1)

        close_arr = df_15m["close"].values.astype(float)
        low_arr = df_15m["low"].values.astype(float)
        high_arr = df_15m["high"].values.astype(float)
        open_arr = df_15m["open"].values.astype(float)
        higher_low_arr = df_15m["higher_low"].values if "higher_low" in df_15m else np.zeros(len(df_15m), dtype=bool)

        h1_values = df_1h[["hi7", "lo7", "vwap24", "atr14", "move_24h"]].values

        for i in range(self._params.touch_window_bars + 1, len(df_15m)):
            ts_open = ts_15m_arr[i]
            if isinstance(ts_open, np.datetime64):
                ts_close = pd.Timestamp(ts_open).to_pydatetime() + timedelta(minutes=15)
            else:
                ts_close = ts_open + timedelta(minutes=15)

            close = close_arr[i]
            low = low_arr[i]
            high = high_arr[i]
            open_price = open_arr[i]

            is_bullish = close > open_price
            is_bearish = close < open_price

            h1_idx = h1_indexer.get_idx(i)
            if h1_idx < 0:
                continue

            if in_position:
                if manual_release_due(entry_time, ts_close, release_at, i == len(df_15m) - 1):
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_LONG,
                        timestamp=ts_close,
                        price=Decimal(str(close)),
                        exit_reason="manual",
                    ))
                    in_position = False
                    continue

                if entry_time and (ts_close - entry_time).days >= self._params.max_hold_days:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_LONG,
                        timestamp=ts_close,
                        price=Decimal(str(close)),
                        exit_reason="expiry",
                    ))
                    in_position = False
                    continue

                if stop_loss and low <= stop_loss:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_LONG,
                        timestamp=ts_close,
                        price=Decimal(str(stop_loss)),
                        exit_reason="stop_loss",
                    ))
                    in_position = False
                    continue

                if take_profit and high >= take_profit:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_LONG,
                        timestamp=ts_close,
                        price=Decimal(str(take_profit)),
                        exit_reason="take_profit_2r",
                    ))
                    in_position = False
                    continue

            else:
                h1_vals = h1_values[h1_idx]
                hi7, lo7, vwap24, atr14, mv24 = h1_vals

                if np.isnan(hi7) or np.isnan(lo7) or np.isnan(vwap24) or np.isnan(atr14):
                    continue

                below_pct = (hi7 - close) / hi7 * 100

                r1_dip = self._params.dip_band_min_pct <= below_pct <= self._params.dip_band_max_pct

                vwap_reclaim_15m = self._check_vwap_reclaim_fast(close_arr, i, vwap24)
                higher_low_15m = higher_low_arr[i]
                r2_trigger = vwap_reclaim_15m or higher_low_15m

                rh = high_arr[max(0, i - self._params.touch_window_bars):i + 1].max()
                rl = low_arr[max(0, i - self._params.touch_window_bars):i + 1].min()

                valid_zones = get_valid_zones_at(
                    all_zones, ts_close, df_1h,
                    window_bars=self._params.zone_window_bars
                )

                hit_zones = [
                    z for z in valid_zones
                    if check_zone_touch(z, rh, rl, close, is_bullish, is_bearish)
                ]
                picked_zone = pick_zone(hit_zones, ZoneSide.LONG)
                r3_zone = picked_zone is not None

                if r3_zone and picked_zone:
                    zone_key = picked_zone.zone_key()
                    if zone_key in used_zones:
                        days_ago = (ts_close - used_zones[zone_key]).days
                        if days_ago < self._params.zone_reuse_days:
                            r3_zone = False

                knife_ok = not np.isnan(mv24) and mv24 >= self._params.knife_filter_pct

                cooling = False
                if last_signal_time:
                    hours_since = (ts_close - last_signal_time).total_seconds() / 3600
                    cooling = hours_since < self._params.cooldown_hours

                entry_zone = None
                if pending is not None:
                    alive = pending.zone.is_valid_at(ts_close) and any(
                        zone is pending.zone for zone in valid_zones
                    )
                    action = advance_fvg_retest(
                        pending,
                        close=close,
                        high=high,
                        low=low,
                        is_bullish=is_bullish,
                        is_bearish=is_bearish,
                        zone_alive=alive,
                        bar_index=i,
                        expiry_bars=self._params.long_retest_expiry_bars,
                    )
                    if action == "drop":
                        pending = None
                    elif (
                        action == "enter"
                        and not cooling
                        and (not self._params.long_recheck_on_entry or (r1_dip and knife_ok))
                    ):
                        entry_zone = pending.zone
                        armed_at = pending.armed_at
                        pending = None
                    else:
                        continue

                if entry_zone is None:
                    if cooling:
                        continue
                    if not (r1_dip and r2_trigger and r3_zone and knife_ok and picked_zone):
                        continue
                    if self._params.long_entry_mode == "immediate":
                        entry_zone = picked_zone
                        armed_at = ts_close
                    else:
                        pending = PendingFvg(zone=picked_zone, armed_at=ts_close, armed_index=i)
                        continue

                picked_zone = entry_zone
                zone_stop = picked_zone.lo * (1 - self._params.zone_stop_buffer_pct)
                atr_stop = close - self._params.atr_stop_multiplier * atr14
                stop_loss = min(zone_stop, atr_stop)

                risk_r = close - stop_loss
                take_profit = close + self._params.target_r_multiple * risk_r

                used_zones[picked_zone.zone_key()] = ts_close
                last_signal_time = ts_close

                signals.append(TradeSignal(
                    signal_type=SignalType.ENTRY_LONG,
                    timestamp=ts_close,
                    price=Decimal(str(close)),
                    stop_loss=Decimal(str(stop_loss)),
                    take_profit=Decimal(str(take_profit)),
                    metadata={
                        "zone_lo": picked_zone.lo,
                        "zone_hi": picked_zone.hi,
                        "zone_type": picked_zone.zone_type.value,
                        "zone_valid_from": picked_zone.valid_from.isoformat(),
                        "zone_origin": _zone_origin_iso(df_1h, picked_zone),
                        "armed_at": armed_at.isoformat(),
                        "below_pct": below_pct,
                        "mv24": mv24,
                        "atr14": atr14,
                        "risk_r": risk_r,
                    },
                ))

                in_position = True
                entry_time = ts_close

        return signals

    def _check_vwap_reclaim_fast(
        self,
        close_arr: np.ndarray,
        current_idx: int,
        vwap: float,
    ) -> bool:
        """Check VWAP reclaim condition (fast array version)."""
        if current_idx < self._params.vwap_lookback_bars + 1:
            return False

        current_close = close_arr[current_idx]

        if current_close <= vwap:
            return False

        lookback = close_arr[current_idx - self._params.vwap_lookback_bars:current_idx]
        return np.any(lookback < vwap)

    def _check_vwap_reclaim(
        self,
        df_15m: pd.DataFrame,
        current_idx: int,
        vwap: float,
    ) -> bool:
        """Check VWAP reclaim condition."""
        if current_idx < self._params.vwap_lookback_bars + 1:
            return False

        current_close = df_15m.iloc[current_idx]["close"]

        if current_close <= vwap:
            return False

        lookback_closes = df_15m.iloc[
            current_idx - self._params.vwap_lookback_bars:current_idx
        ]["close"]

        return (lookback_closes < vwap).any()


class DipDeskShortStrategy(BaseStrategy):
    """
    Dip Desk Short (R2) Strategy.

    PAPER-ONLY: Spot DEX cannot short. This is for signal generation
    and paper trading analysis only.

    Entry conditions (all must be true):
    - S-r1 (Rally): >= 3% above 7-day low
    - S-r2 (15m trigger): VWAP loss OR lower high
    - S-r3 (Zone): Valid FVG/IFVG zone touch (not pure IFVG)
    - S-ema4h: Price < EMA50 4h
    - S-d1: Price < EMA20 1d (or EMA20 unavailable)

    Exit rules:
    - Stop loss: further of (zone_hi * 1.001) or (P + 2*ATR)
    - Trailing stop: 1R behind best low after reaching +1R
    - Max hold: 5 days
    """

    def __init__(self, **kwargs: Any):
        self._params = DipDeskParams(**kwargs)

    @property
    def name(self) -> str:
        return "dip_desk_short"

    @property
    def params(self) -> dict[str, Any]:
        return {
            "rally_min_pct": self._params.rally_min_pct,
            "atr_stop_multiplier": self._params.atr_stop_multiplier,
            "trail_at_r": self._params.trail_at_r,
            "trail_gap_r": self._params.trail_gap_r,
            "max_hold_days": self._params.max_hold_days,
            "zone_window_bars": self._params.zone_window_bars,
        }

    def prepare(self, df: pd.DataFrame) -> pd.DataFrame:
        """Prepare 15m DataFrame."""
        self.validate_dataframe(df)
        return df.copy()

    def prepare_mtf(self, mtf_data: MultiTimeframeData) -> dict[str, pd.DataFrame]:
        """Prepare all timeframes with indicators."""
        mtf_data.validate()

        df_15m = mtf_data.df_15m.copy()
        df_1h = mtf_data.df_1h.copy()
        df_4h = mtf_data.df_4h.copy()
        df_1d = mtf_data.df_1d.copy()

        df_1h["vwap24"] = vwap_rolling(
            df_1h["high"], df_1h["low"], df_1h["close"], df_1h["volume"],
            period=self._params.vwap_period,
        )
        df_1h["atr14"] = atr(
            df_1h["high"], df_1h["low"], df_1h["close"],
            period=self._params.atr_period,
        )
        hi7, lo7 = range_7d(df_1h["high"], df_1h["low"], bars=self._params.range_7d_bars)
        df_1h["hi7"] = hi7
        df_1h["lo7"] = lo7

        df_4h["ema50"] = ema(df_4h["close"], self._params.ema_4h_period)

        df_1d["ema20"] = ema(df_1d["close"], self._params.ema_1d_period)

        pivot_highs = pivot_high_fractal(
            df_15m["high"],
            self._params.pivot_left_bars,
            self._params.pivot_right_bars,
        )
        df_15m["pivot_high"] = pivot_highs
        df_15m["lower_high"] = lower_high(
            df_15m["close"], pivot_highs,
            right_bars=self._params.pivot_right_bars
        )

        return {
            "15m": df_15m,
            "1h": df_1h,
            "4h": df_4h,
            "1d": df_1d,
        }

    def generate_signals(self, df: pd.DataFrame) -> list[TradeSignal]:
        """Generate signals from single timeframe (not recommended)."""
        return []

    def generate_signals_mtf(
        self,
        prepared_data: dict[str, pd.DataFrame],
        release_at: dict[datetime, datetime] | None = None,
    ) -> list[TradeSignal]:
        """
        Generate short entry and exit signals from multi-timeframe data.

        Uses trailing stop logic after +1R.
        """
        used_zones: dict[str, datetime] = {}
        last_signal_time: datetime | None = None

        df_15m = prepared_data["15m"]
        df_1h = prepared_data["1h"]
        df_4h = prepared_data["4h"]
        df_1d = prepared_data["1d"]

        all_zones = detect_fvg_zones_pit(df_1h, ZoneSide.SHORT)

        signals: list[TradeSignal] = []

        in_position = False
        pending: PendingFvg | None = None
        entry_price: float | None = None
        entry_time: datetime | None = None
        stop_loss: float | None = None
        risk_r: float | None = None
        best_r: float = 0.0
        trailing: bool = False

        ts_15m_arr = df_15m["timestamp"].values
        ts_15m_close = ts_15m_arr + np.timedelta64(15, "m")

        h1_indexer = HTFIndexer(ts_15m_close, df_1h["timestamp"].values, 1)
        h4_indexer = HTFIndexer(ts_15m_close, df_4h["timestamp"].values, 4)
        d1_indexer = HTFIndexer(ts_15m_close, df_1d["timestamp"].values, 24)

        close_arr = df_15m["close"].values.astype(float)
        low_arr = df_15m["low"].values.astype(float)
        high_arr = df_15m["high"].values.astype(float)
        open_arr = df_15m["open"].values.astype(float)
        lower_high_arr = df_15m["lower_high"].values if "lower_high" in df_15m else np.zeros(len(df_15m), dtype=bool)

        h1_values = df_1h[["hi7", "lo7", "vwap24", "atr14"]].values
        h4_ema50 = df_4h["ema50"].values if "ema50" in df_4h else np.full(len(df_4h), np.nan)
        d1_ema20 = df_1d["ema20"].values if "ema20" in df_1d else np.full(len(df_1d), np.nan)

        for i in range(self._params.touch_window_bars + 1, len(df_15m)):
            ts_open = ts_15m_arr[i]
            if isinstance(ts_open, np.datetime64):
                ts_close = pd.Timestamp(ts_open).to_pydatetime() + timedelta(minutes=15)
            else:
                ts_close = ts_open + timedelta(minutes=15)

            close = close_arr[i]
            low = low_arr[i]
            high = high_arr[i]
            open_price = open_arr[i]

            is_bullish = close > open_price
            is_bearish = close < open_price

            h1_idx = h1_indexer.get_idx(i)
            h4_idx = h4_indexer.get_idx(i)
            d1_idx = d1_indexer.get_idx(i)

            if h1_idx < 0:
                continue

            if in_position and entry_price and risk_r:
                if manual_release_due(entry_time, ts_close, release_at, i == len(df_15m) - 1):
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_SHORT,
                        timestamp=ts_close,
                        price=Decimal(str(close)),
                        exit_reason="manual",
                    ))
                    in_position = False
                    best_r = 0.0
                    trailing = False
                    continue

                if entry_time and (ts_close - entry_time).days >= self._params.max_hold_days:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_SHORT,
                        timestamp=ts_close,
                        price=Decimal(str(close)),
                        exit_reason="expiry",
                    ))
                    in_position = False
                    best_r = 0.0
                    trailing = False
                    continue

                state = ShortTrailState(
                    stop=float(stop_loss) if stop_loss is not None else float("inf"),
                    best_r=best_r,
                    trailing=trailing,
                )
                state, stopped = advance_short_trail(
                    state,
                    entry=entry_price,
                    risk=risk_r,
                    high=high,
                    low=low,
                    trail_at_r=self._params.trail_at_r,
                    trail_gap_r=self._params.trail_gap_r,
                )
                if stopped:
                    signals.append(TradeSignal(
                        signal_type=SignalType.EXIT_SHORT,
                        timestamp=ts_close,
                        price=Decimal(str(state.stop)),
                        exit_reason="trail_stop" if state.trailing else "stop_loss",
                    ))
                    in_position = False
                    best_r = 0.0
                    trailing = False
                    continue

                best_r = state.best_r
                trailing = state.trailing
                if state.stop != float("inf"):
                    stop_loss = state.stop

            else:
                h1_vals = h1_values[h1_idx]
                hi7, lo7, vwap24, atr14 = h1_vals

                if np.isnan(hi7) or np.isnan(lo7) or np.isnan(vwap24) or np.isnan(atr14):
                    continue

                above_pct = (close - lo7) / lo7 * 100

                r1_rally = above_pct >= self._params.rally_min_pct

                vwap_loss_15m = self._check_vwap_loss_fast(close_arr, i, vwap24)
                lower_high_15m = lower_high_arr[i]
                r2_trigger = vwap_loss_15m or lower_high_15m

                rh = high_arr[max(0, i - self._params.touch_window_bars):i + 1].max()
                rl = low_arr[max(0, i - self._params.touch_window_bars):i + 1].min()

                valid_zones = get_valid_zones_at(
                    all_zones, ts_close, df_1h,
                    window_bars=self._params.zone_window_bars
                )

                hit_zones = [
                    z for z in valid_zones
                    if check_zone_touch(z, rh, rl, close, is_bullish, is_bearish)
                ]
                picked_zone = pick_zone(hit_zones, ZoneSide.SHORT)
                r3_zone = picked_zone is not None

                if r3_zone and picked_zone:
                    zone_key = picked_zone.zone_key()
                    if zone_key in used_zones:
                        days_ago = (ts_close - used_zones[zone_key]).days
                        if days_ago < self._params.zone_reuse_days:
                            r3_zone = False

                ema50_4h = h4_ema50[h4_idx] if h4_idx >= 0 else np.nan
                ema_4h_ok = not np.isnan(ema50_4h) and close < ema50_4h

                ema20_1d = d1_ema20[d1_idx] if d1_idx >= 0 else np.nan
                d1_ok = np.isnan(ema20_1d) or close < ema20_1d

                cooling = False
                if last_signal_time:
                    hours_since = (ts_close - last_signal_time).total_seconds() / 3600
                    cooling = hours_since < self._params.cooldown_hours

                entry_zone = None
                if pending is not None:
                    alive = pending.zone.is_valid_at(ts_close) and any(
                        zone is pending.zone for zone in valid_zones
                    )
                    action = advance_fvg_retest(
                        pending,
                        close=close,
                        high=high,
                        low=low,
                        is_bullish=is_bullish,
                        is_bearish=is_bearish,
                        zone_alive=alive,
                        bar_index=i,
                        expiry_bars=self._params.short_retest_expiry_bars,
                    )
                    if action == "drop":
                        pending = None
                    elif (
                        action == "enter"
                        and not cooling
                        and (
                            not self._params.short_recheck_on_entry
                            or (r1_rally and ema_4h_ok and d1_ok)
                        )
                    ):
                        entry_zone = pending.zone
                        armed_at = pending.armed_at
                        pending = None
                    else:
                        continue

                if entry_zone is None:
                    if not ema_4h_ok or not d1_ok or cooling:
                        continue
                    if not (r1_rally and r2_trigger and r3_zone and picked_zone):
                        continue
                    if self._params.short_entry_mode == "immediate":
                        entry_zone = picked_zone
                        armed_at = ts_close
                    else:
                        pending = PendingFvg(zone=picked_zone, armed_at=ts_close, armed_index=i)
                        continue

                picked_zone = entry_zone
                zone_stop = picked_zone.hi * (1 + self._params.zone_stop_buffer_pct)
                atr_stop = close + self._params.atr_stop_multiplier * atr14
                stop_loss = max(zone_stop, atr_stop)

                risk_r = stop_loss - close

                used_zones[picked_zone.zone_key()] = ts_close
                last_signal_time = ts_close

                signals.append(TradeSignal(
                    signal_type=SignalType.ENTRY_SHORT,
                    timestamp=ts_close,
                    price=Decimal(str(close)),
                    stop_loss=Decimal(str(stop_loss)),
                    metadata={
                        "zone_lo": picked_zone.lo,
                        "zone_hi": picked_zone.hi,
                        "zone_type": picked_zone.zone_type.value,
                        "zone_valid_from": picked_zone.valid_from.isoformat(),
                        "zone_origin": _zone_origin_iso(df_1h, picked_zone),
                        "armed_at": armed_at.isoformat(),
                        "above_pct": above_pct,
                        "atr14": atr14,
                        "risk_r": risk_r,
                        "paper_only": True,
                    },
                ))

                in_position = True
                entry_price = close
                entry_time = ts_close
                best_r = 0.0
                trailing = False

        return signals

    def _check_vwap_loss_fast(
        self,
        close_arr: np.ndarray,
        current_idx: int,
        vwap: float,
    ) -> bool:
        """Check VWAP loss condition (fast array version)."""
        if current_idx < self._params.vwap_lookback_bars + 1:
            return False

        current_close = close_arr[current_idx]

        if current_close >= vwap:
            return False

        lookback = close_arr[current_idx - self._params.vwap_lookback_bars:current_idx]
        return np.any(lookback > vwap)

    def _check_vwap_loss(
        self,
        df_15m: pd.DataFrame,
        current_idx: int,
        vwap: float,
    ) -> bool:
        """Check VWAP loss condition."""
        if current_idx < self._params.vwap_lookback_bars + 1:
            return False

        current_close = df_15m.iloc[current_idx]["close"]

        if current_close >= vwap:
            return False

        lookback_closes = df_15m.iloc[
            current_idx - self._params.vwap_lookback_bars:current_idx
        ]["close"]

        return (lookback_closes > vwap).any()
