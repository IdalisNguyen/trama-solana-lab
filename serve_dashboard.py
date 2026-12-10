#!/usr/bin/env python3
"""Serve the trading dashboard from Coingecko on-chain Solana pool data.

Bind address is localhost only. The handler serves dashboard.html and the
read-only market endpoints. It does not expose the rest of the repository.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sqlalchemy import inspect, text

from lab.coingecko.client import CoingeckoClient
from lab.db.models import DashboardSignal
from lab.db.session import get_engine, get_session
from lab.strategy.dip_desk import replay_short_trail

INTERVALS = {"5m", "15m", "1h", "4h", "1d"}
HOST = "127.0.0.1"
PORT = 8765
POOLS = {
    "BTC": {
        "symbol": "BTC",
        "address": "HxA6SKW5qA4o12fjVgTpXdq2YnZ5Zv1s7SB4FFomsyLM",
        "label": "cbBTC/USDC",
        "name": "Coinbase BTC",
    },
    "ETH": {
        "symbol": "ETH",
        "address": "HktfL7iwGKT5QHjywQkcDnZXScoh811k7akrMZJkCcEF",
        "label": "WETH/SOL",
        "name": "Wrapped ETH · giá USD",
    },
    "SOL": {
        "symbol": "SOL",
        "address": "Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE",
        "label": "SOL/USDC",
        "name": "Solana · pool thanh khoản lớn nhất",
    },
}
_signal_cache: dict[str, tuple[float, dict]] = {}
_signal_lock = threading.Lock()
_store_lock = threading.Lock()
_LEGACY_JSON = Path(__file__).resolve().parent / "data" / "dashboard_signals.json"


def _pool(symbol: str) -> dict:
    key = symbol.strip().upper()
    pool = POOLS.get(key)
    if pool is None:
        raise ValueError("unknown pool")
    return pool


def _parse_symbols(raw: str | None) -> list[str]:
    if not raw:
        return list(POOLS)
    symbols = [part.strip().upper() for part in raw.split(",") if part.strip()]
    if not symbols or len(symbols) > 10:
        raise ValueError("invalid symbol list")
    for symbol in symbols:
        _pool(symbol)
    return symbols


_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:
        print(f"[dashboard] {self.address_string()} {fmt % args}")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path in ("/", "/dashboard.html"):
                self._file()
                return
            if parsed.path == "/api/klines":
                self._klines(query)
                return
            if parsed.path == "/api/tickers":
                self._tickers(query)
                return
            if parsed.path == "/api/signal":
                self._signal(query)
                return
            if parsed.path == "/api/signals":
                symbol = _pool(query.get("symbol", ["BTC"])[0])["symbol"]
                self._json(200, list_signals(symbol))
                return
            self._json(404, {"error": "not found"})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except _CLIENT_GONE:
            return
        except Exception as exc:
            self._json(502, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/signals":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode() or "{}")
            row_id = str(body.get("id") or "")
            if not row_id:
                raise ValueError("missing signal id")
            if body.get("closed") is True:
                row = close_signal(row_id)
            else:
                row = set_signal_applied(row_id, bool(body.get("applied")))
            self._json(200, row)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except _CLIENT_GONE:
            return
        except Exception as exc:
            self._json(502, {"error": str(exc)})

    def _file(self) -> None:
        html = (__file__ and __import__("pathlib").Path(__file__).with_name("dashboard.html")).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html)

    def _klines(self, query: dict[str, list[str]]) -> None:
        symbol = _pool(query.get("symbol", ["BTC"])[0])["symbol"]
        interval = query.get("interval", ["15m"])[0]
        if interval not in INTERVALS:
            raise ValueError("invalid interval")
        limit = int(query.get("limit", ["500"])[0])
        limit = max(2, min(limit, 1000))
        self._json(200, asyncio.run(_klines(symbol, interval, limit)))

    def _tickers(self, query: dict[str, list[str]]) -> None:
        symbols = _parse_symbols(query.get("symbols", [""])[0])
        self._json(200, asyncio.run(_tickers(symbols)))

    def _signal(self, query: dict[str, list[str]]) -> None:
        symbol = _pool(query.get("symbol", ["BTC"])[0])["symbol"]
        now = time.time()
        with _signal_lock:
            cached = _signal_cache.get(symbol)
            payload = cached[1] if cached and now - cached[0] < 60 else None
        if payload is None:
            payload = compute_signal(symbol)
            with _signal_lock:
                _signal_cache[symbol] = (now, payload)
        self._json(200, remember_signal(payload))

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except _CLIENT_GONE:
            return


def _bars(points: list) -> list[dict]:
    ordered = sorted(points, key=lambda point: point.timestamp)
    return [
        {
            "time": int(point.timestamp),
            "open": float(point.open),
            "high": float(point.high),
            "low": float(point.low),
            "close": float(point.close),
            "volume": float(point.volume),
        }
        for point in ordered
    ]


def _frame(points: list):
    import pandas as pd

    bars = _bars(points)
    return pd.DataFrame(
        {
            "timestamp": pd.to_datetime([bar["time"] for bar in bars], unit="s"),
            "open": [bar["open"] for bar in bars],
            "high": [bar["high"] for bar in bars],
            "low": [bar["low"] for bar in bars],
            "close": [bar["close"] for bar in bars],
            "volume": [bar["volume"] for bar in bars],
        }
    )


async def _klines(symbol: str, interval: str, limit: int) -> list[dict]:
    pool = _pool(symbol)
    async with CoingeckoClient() as client:
        if interval == "5m":
            response = await client.get_pool_ohlcv_minute(pool["address"], aggregate=5, limit=limit)
        elif interval == "15m":
            response = await client.get_pool_ohlcv_minute(pool["address"], aggregate=15, limit=limit)
        elif interval == "1h":
            response = await client.get_pool_ohlcv(pool["address"], timeframe="hour", aggregate=1, limit=limit)
        elif interval == "4h":
            response = await client.get_pool_ohlcv(pool["address"], timeframe="hour", aggregate=4, limit=limit)
        else:
            response = await client.get_pool_ohlcv_day(pool["address"], limit=min(limit, 183))
    return _bars(response.to_datapoints())


def _number(value: object) -> float:
    if value in (None, ""):
        return 0.0
    return float(value)


async def _tickers(symbols: list[str]) -> list[dict]:
    async with CoingeckoClient() as client:
        payload = []
        for symbol in symbols:
            pool = _pool(symbol)
            info = await client.get_pool(pool["address"])
            hours = await client.get_pool_ohlcv(pool["address"], timeframe="hour", aggregate=1, limit=24)
            attributes = info.attributes
            points = hours.to_datapoints()
            change = (attributes.price_change_percentage or {}).get("h24")
            volume = (attributes.volume_usd or {}).get("h24")
            payload.append(
                {
                    "symbol": symbol,
                    "label": pool["label"],
                    "name": attributes.name or pool["name"],
                    "last": _number(attributes.base_token_price_usd),
                    "changePct": _number(change),
                    "high": max((point.high for point in points), default=None),
                    "low": min((point.low for point in points), default=None),
                    "volume": _number(volume),
                    "reserve": _number(attributes.reserve_in_usd),
                }
            )
        return payload


async def _strategy_frames(address: str) -> dict:
    async with CoingeckoClient() as client:
        candles = {
            "15m": await client.fetch_full_15m_history(address, max_candles=2500),
            "1h": await client.fetch_full_ohlcv_history(
                address, timeframe="hour", aggregate=1, max_candles=1000
            ),
            "4h": await client.fetch_full_ohlcv_history(
                address, timeframe="hour", aggregate=4, max_candles=400
            ),
            "1d": await client.fetch_full_daily_history(address, max_candles=120),
        }
    return {name: _frame(ohlcv.data) for name, ohlcv in candles.items()}


def _utc_stamp(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(tzinfo=timezone.utc).isoformat()


def _ensure_table() -> None:
    engine = get_engine()
    DashboardSignal.__table__.create(bind=engine, checkfirst=True)
    columns = {column["name"] for column in inspect(engine).get_columns("dashboard_signals")}
    statements = []
    if "closed" not in columns:
        statements.append(
            "ALTER TABLE dashboard_signals ADD COLUMN closed BOOLEAN NOT NULL DEFAULT FALSE"
        )
    if "closed_at" not in columns:
        statements.append("ALTER TABLE dashboard_signals ADD COLUMN closed_at TIMESTAMP")
    if statements:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(text(statement))
    _import_legacy_json()


def _import_legacy_json() -> None:
    """Move rows written by the old JSON file into dashboard_signals once."""
    if not _LEGACY_JSON.exists():
        return
    try:
        data = json.loads(_LEGACY_JSON.read_text())
    except (OSError, json.JSONDecodeError):
        return
    rows = data.get("signals") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return
    with get_session() as session:
        for raw in rows:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            if session.get(DashboardSignal, raw["id"]) is not None:
                continue
            saved = raw.get("savedAt")
            try:
                saved_at = datetime.fromisoformat(saved) if isinstance(saved, str) else datetime.now(timezone.utc)
            except ValueError:
                saved_at = datetime.now(timezone.utc)
            if saved_at.tzinfo is not None:
                saved_at = saved_at.astimezone(timezone.utc).replace(tzinfo=None)
            session.add(DashboardSignal(
                id=str(raw["id"]),
                symbol=str(raw.get("symbol") or ""),
                applied=bool(raw.get("applied")),
                saved_at=saved_at,
                payload=raw.get("signal") or {},
            ))
    _LEGACY_JSON.rename(_LEGACY_JSON.with_name("dashboard_signals.json.imported"))


def _public_row(row: object) -> dict:
    saved = row.saved_at
    if saved.tzinfo is None:
        saved = saved.replace(tzinfo=timezone.utc)
    return {
        "id": row.id,
        "symbol": row.symbol,
        "applied": bool(row.applied),
        "closed": bool(row.closed),
        "savedAt": saved.isoformat(),
        "signal": row.payload,
    }


def list_signals(symbol: str | None = None) -> list[dict]:
    """Return saved dashboard signals, newest first."""
    _ensure_table()
    with get_session() as session:
        query = session.query(DashboardSignal).order_by(DashboardSignal.saved_at.desc())
        if symbol:
            query = query.filter(DashboardSignal.symbol == symbol)
        return [_public_row(row) for row in query.limit(100).all()]


def remember_signal(payload: dict) -> dict:
    """Keep a computed signal. A later dismissal stays dismissed."""
    if not payload.get("active") or not payload.get("entryTime"):
        return {**payload, "id": None, "applied": False}
    row_id = f"{payload['symbol']}|{payload['entryTime']}"
    _ensure_table()
    with _store_lock, get_session() as session:
        found = session.get(DashboardSignal, row_id)
        if found is None:
            session.query(DashboardSignal).filter(DashboardSignal.symbol == payload["symbol"]).update(
                {DashboardSignal.applied: False},
                synchronize_session=False,
            )
            found = DashboardSignal(
                id=row_id,
                symbol=payload["symbol"],
                applied=True,
                saved_at=datetime.now(timezone.utc).replace(tzinfo=None),
                payload=dict(payload),
            )
            session.add(found)
        else:
            found.symbol = payload["symbol"]
            found.payload = dict(payload)
        session.flush()
        applied = bool(found.applied)
        closed = bool(found.closed)
    return {**payload, "id": row_id, "applied": applied, "closed": closed}


def close_signal(row_id: str) -> dict:
    """Close one paper trade so the next scan can look for a new entry."""
    _ensure_table()
    with _store_lock, get_session() as session:
        found = session.get(DashboardSignal, row_id)
        if found is None:
            raise ValueError("unknown signal")
        found.closed = True
        found.closed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        found.applied = False
        session.flush()
        symbol = found.symbol
        public = _public_row(found)
    with _signal_lock:
        _signal_cache.pop(symbol, None)
    return public


def closed_releases(symbol: str) -> dict[datetime, datetime]:
    """Entry times the user closed, mapped to the close time."""
    _ensure_table()
    releases: dict[datetime, datetime] = {}
    with get_session() as session:
        rows = (
            session.query(DashboardSignal)
            .filter(DashboardSignal.symbol == symbol, DashboardSignal.closed.is_(True))
            .all()
        )
        for row in rows:
            entry = _entry_time(row)
            if entry is None:
                continue
            releases[entry] = row.closed_at or entry
    return releases


def _entry_time(row: DashboardSignal) -> datetime | None:
    raw = row.payload.get("entryTime") if isinstance(row.payload, dict) else None
    if not isinstance(raw, str) and "|" in row.id:
        raw = row.id.split("|", 1)[1]
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def set_signal_applied(row_id: str, applied: bool) -> dict:
    """Show or hide one saved signal. Only one signal per pair stays on the chart."""
    _ensure_table()
    with _store_lock, get_session() as session:
        found = session.get(DashboardSignal, row_id)
        if found is None:
            raise ValueError("unknown signal")
        if applied:
            session.query(DashboardSignal).filter(DashboardSignal.symbol == found.symbol).update(
                {DashboardSignal.applied: False},
                synchronize_session=False,
            )
            found.applied = True
        else:
            found.applied = False
        session.flush()
        return _public_row(found)


def _bar_open_unix(close_time: datetime) -> int:
    if close_time.tzinfo is not None:
        close_time = close_time.astimezone(timezone.utc).replace(tzinfo=None)
    opened = close_time - timedelta(minutes=15)
    return int(opened.replace(tzinfo=timezone.utc).timestamp())


def _zone_unix(raw: object) -> int | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        value = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return int(value.replace(tzinfo=timezone.utc).timestamp())


def _fvg(signal: object) -> dict | None:
    meta = getattr(signal, "metadata", None) or {}
    lo = meta.get("zone_lo")
    hi = meta.get("zone_hi")
    if lo is None or hi is None:
        return None
    return {
        "lo": float(lo),
        "hi": float(hi),
        "type": str(meta.get("zone_type") or "FVG"),
        "time": _zone_unix(meta.get("zone_valid_from")),
        "origin": _zone_unix(meta.get("zone_origin")),
    }


def _bars_after_entry(frame, entry_time: datetime) -> list[tuple[float, float]]:
    """15m highs and lows whose close is strictly after the entry timestamp."""
    entry_naive = entry_time.replace(tzinfo=None)
    bars: list[tuple[float, float]] = []
    for row in frame.itertuples(index=False):
        close_time = row.timestamp.to_pydatetime().replace(tzinfo=None) + timedelta(minutes=15)
        if close_time <= entry_naive:
            continue
        bars.append((float(row.high), float(row.low)))
    return bars


def _short_trail(frame, entry_time: datetime, entry: float, initial_stop: float, risk: float) -> tuple[float, bool, float]:
    """Replay the R2 stop with the same function the backtest uses."""
    state = replay_short_trail(
        _bars_after_entry(frame, entry_time),
        entry=entry,
        initial_stop=initial_stop,
        risk=risk,
    )
    return state.stop, state.trailing, state.best_r


def _open_trade(signals: list) -> tuple[object | None, object | None]:
    current = None
    last_exit = None
    for signal in signals:
        if signal.is_entry:
            current = signal
        elif signal.is_exit and current is not None:
            last_exit = signal
            current = None
    return current, last_exit


def _pack(symbol: str, strategy: str, side: str, signal: object, frame_15m) -> dict:
    entry = float(signal.price)
    initial_stop = float(signal.stop_loss)
    risk = (entry - initial_stop) if side == "long" else (initial_stop - entry)
    payload = {
        "symbol": symbol,
        "active": True,
        "strategy": strategy,
        "side": side,
        "entry": entry,
        "initialStop": initial_stop,
        "stopLoss": initial_stop,
        "risk": risk,
        "breakeven": entry,
        "plus1r": None,
        "tp": None,
        "trailing": False,
        "bestR": 0.0,
        "barTime": _bar_open_unix(signal.timestamp),
        "entryTime": _utc_stamp(signal.timestamp),
        "lastExitReason": None,
        "lastExitTime": None,
        "fvg": _fvg(signal),
    }
    if side == "long":
        payload["tp"] = entry + 2 * risk
        return payload
    current_stop, trailing, best_r = _short_trail(frame_15m, signal.timestamp, entry, initial_stop, risk)
    payload["stopLoss"] = current_stop
    payload["plus1r"] = entry - risk
    payload["trailing"] = trailing
    payload["bestR"] = best_r
    return payload


def _flat(symbol: str, reason: str | None = None, when: str | None = None) -> dict:
    return {
        "symbol": symbol,
        "active": False,
        "strategy": "dip_desk",
        "side": None,
        "entry": None,
        "initialStop": None,
        "stopLoss": None,
        "risk": None,
        "breakeven": None,
        "plus1r": None,
        "tp": None,
        "trailing": False,
        "bestR": None,
        "barTime": None,
        "entryTime": None,
        "lastExitReason": reason,
        "lastExitTime": when,
        "fvg": None,
        "id": None,
        "applied": False,
    }


def compute_signal(symbol: str) -> dict:
    """Run Dip Desk on Coingecko USD candles and return the open trade, if any."""
    from lab.strategy.dip_desk import DipDeskLongStrategy, DipDeskShortStrategy, MultiTimeframeData

    pool = _pool(symbol)
    releases = closed_releases(symbol)
    frames = asyncio.run(_strategy_frames(pool["address"]))
    mtf = MultiTimeframeData(frames["15m"], frames["1h"], frames["4h"], frames["1d"])
    candidates: list[tuple[datetime, dict, object | None]] = []
    for strategy, side in (
        (DipDeskLongStrategy(), "long"),
        (DipDeskShortStrategy(), "short"),
    ):
        prepared = strategy.prepare_mtf(mtf)
        signals = strategy.generate_signals_mtf(prepared, release_at=releases)
        current, last_exit = _open_trade(signals)
        if current is not None and current.stop_loss is not None:
            packed = _pack(symbol, strategy.name, side, current, frames["15m"])
            candidates.append((current.timestamp, packed, None))
        elif signals:
            latest = signals[-1]
            candidates.append((latest.timestamp, {}, last_exit or latest))

    if not candidates:
        return _flat(symbol)

    open_ones = [item for item in candidates if item[1]]
    if open_ones:
        open_ones.sort(key=lambda item: item[0])
        return open_ones[-1][1]

    last = max(candidates, key=lambda item: item[0])[2]
    reason = getattr(last, "exit_reason", None) if last is not None else None
    when = _utc_stamp(last.timestamp) if last is not None else None
    return _flat(symbol, reason, when)


def main() -> None:
    _ensure_table()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Dashboard: http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
