"""Pinned pool list and the published backtest window.

CoinGecko's daily megafilter changes, so the published numbers use the
addresses in ``universe/pools.txt`` and bars inside a fixed UTC window.
"""

from datetime import date, datetime, time, timedelta
from pathlib import Path

DEFAULT_FROM = date(2026, 5, 1)
DEFAULT_TO = date(2026, 12, 10)


def pinned_universe_path() -> Path:
    """Path to the committed pool-address file."""
    return Path(__file__).resolve().parents[1] / "universe" / "pools.txt"


def read_pinned_addresses(path: Path | None = None) -> list[str]:
    """Read pool addresses, preserving file order and dropping comments."""
    text = (path or pinned_universe_path()).read_text(encoding="utf-8")
    addresses: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line in seen:
            continue
        seen.add(line)
        addresses.append(line)
    return addresses


def parse_iso_date(value: str) -> date:
    """Parse a YYYY-MM-DD date."""
    return date.fromisoformat(value)


def window_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Inclusive calendar dates as a half-open UTC range [start, end+1day)."""
    if end < start:
        raise ValueError(f"end {end} is before start {start}")
    start_at = datetime.combine(start, time.min)
    end_at = datetime.combine(end + timedelta(days=1), time.min)
    return start_at, end_at


def clip_frame(df, start: date | None, end: date | None):
    """Keep rows whose timestamp falls inside the inclusive date window."""
    if df is None or (start is None and end is None):
        return df
    timestamp = df["timestamp"]
    mask = timestamp.notna()
    if start is not None:
        mask = mask & (timestamp >= datetime.combine(start, time.min))
    if end is not None:
        end_at = datetime.combine(end + timedelta(days=1), time.min)
        mask = mask & (timestamp < end_at)
    return df.loc[mask].reset_index(drop=True)
