#!/usr/bin/env python3
"""Serve the trading dashboard and proxy public Binance spot market data.

Bind address is localhost only. No API key. The handler serves dashboard.html
and three read-only endpoints; it does not expose the rest of the repository.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BINANCE = "https://api.binance.com"
INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d"}
SYMBOL_OK = __import__("re").compile(r"^[A-Z0-9]{5,20}$")
HOST = "127.0.0.1"
PORT = 8765
_signal_cache: dict[str, tuple[float, dict]] = {}
_signal_lock = threading.Lock()


def _binance(path: str) -> object:
    request = urllib.request.Request(
        BINANCE + path,
        headers={"User-Agent": "trama-solana-lab-dashboard"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def _parse_symbols(raw: str | None) -> list[str]:
    if not raw:
        raise ValueError("missing symbol")
    symbols = [part.strip().upper() for part in raw.split(",") if part.strip()]
    if not symbols or len(symbols) > 40:
        raise ValueError("invalid symbol list")
    for symbol in symbols:
        if SYMBOL_OK.fullmatch(symbol) is None:
            raise ValueError(f"invalid symbol: {symbol}")
    return symbols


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
            if parsed.path == "/api/book":
                self._book(query)
                return
            if parsed.path == "/api/signal":
                self._signal(query)
                return
            self._json(404, {"error": "not found"})
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            self._json(502, {"error": detail or exc.reason})
        except Exception as exc:  # network and parse failures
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
        symbol = _parse_symbols(query.get("symbol", [""])[0])[0]
        interval = query.get("interval", ["15m"])[0]
        if interval not in INTERVALS:
            raise ValueError("invalid interval")
        limit = int(query.get("limit", ["500"])[0])
        limit = max(10, min(limit, 1000))
        path = f"/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
        rows = _binance(path)
        bars = [
            {
                "time": int(row[0] / 1000),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            }
            for row in rows
        ]
        self._json(200, bars)

    def _tickers(self, query: dict[str, list[str]]) -> None:
        symbols = _parse_symbols(query.get("symbols", [""])[0])
        encoded = urllib.parse.quote(json.dumps(symbols, separators=(",", ":")))
        rows = _binance(f"/api/v3/ticker/24hr?symbols={encoded}")
        if isinstance(rows, dict):
            rows = [rows]
        payload = [
            {
                "symbol": row["symbol"],
                "last": float(row["lastPrice"]),
                "open": float(row["openPrice"]),
                "high": float(row["highPrice"]),
                "low": float(row["lowPrice"]),
                "volume": float(row["volume"]),
                "changePct": float(row["priceChangePercent"]),
            }
            for row in rows
        ]
        self._json(200, payload)

    def _book(self, query: dict[str, list[str]]) -> None:
        symbol = _parse_symbols(query.get("symbol", [""])[0])[0]
        row = _binance(f"/api/v3/ticker/bookTicker?symbol={symbol}")
        self._json(
            200,
            {
                "symbol": row["symbol"],
                "bid": float(row["bidPrice"]),
                "ask": float(row["askPrice"]),
            },
        )

    def _signal(self, query: dict[str, list[str]]) -> None:
        symbol = _parse_symbols(query.get("symbol", [""])[0])[0]
        now = time.time()
        with _signal_lock:
            cached = _signal_cache.get(symbol)
            if cached and now - cached[0] < 60:
                self._json(200, cached[1])
                return
        payload = compute_signal(symbol)
        with _signal_lock:
            _signal_cache[symbol] = (now, payload)
        self._json(200, payload)

    def _json(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def _history(symbol: str, interval: str, bars: int) -> list:
    collected: list = []
    end_ms: int | None = None
    seen_open: int | None = None
    while len(collected) < bars:
        path = f"/api/v3/klines?symbol={symbol}&interval={interval}&limit=1000"
        if end_ms is not None:
            path += f"&endTime={end_ms}"
        batch = _binance(path)
        if not isinstance(batch, list) or not batch:
            break
        if end_ms is not None:
            batch = [row for row in batch if int(row[0]) <= end_ms]
        if not batch:
            break
        first_open = int(batch[0][0])
        if seen_open is not None and first_open >= seen_open:
            break
        seen_open = first_open
        collected = batch + collected
        end_ms = first_open - 1
        if len(batch) < 2:
            break
    unique = {int(row[0]): row for row in collected}
    ordered = [unique[key] for key in sorted(unique)]
    return ordered[-bars:]


def _frame(rows: list):
    import pandas as pd

    return pd.DataFrame(
        {
            "timestamp": pd.to_datetime([int(row[0]) for row in rows], unit="ms"),
            "open": [float(row[1]) for row in rows],
            "high": [float(row[2]) for row in rows],
            "low": [float(row[3]) for row in rows],
            "close": [float(row[4]) for row in rows],
            "volume": [float(row[5]) for row in rows],
        }
    )


def _utc_stamp(value: datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(tzinfo=timezone.utc).isoformat()


def _bar_open_unix(close_time: datetime) -> int:
    if close_time.tzinfo is not None:
        close_time = close_time.astimezone(timezone.utc).replace(tzinfo=None)
    opened = close_time - timedelta(minutes=15)
    return int(opened.replace(tzinfo=timezone.utc).timestamp())


def _targets(entry: float, stop: float, side: str) -> tuple[float, float, float, float]:
    risk = (entry - stop) if side == "long" else (stop - entry)
    if side == "long":
        return entry + risk, entry + 2 * risk, entry + 3 * risk, risk
    return entry - risk, entry - 2 * risk, entry - 3 * risk, risk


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


def _pack(symbol: str, strategy: str, side: str, signal: object) -> dict:
    entry = float(signal.price)
    stop = float(signal.stop_loss)
    tp1, tp2, tp3, risk = _targets(entry, stop, side)
    return {
        "symbol": symbol,
        "active": True,
        "strategy": strategy,
        "side": side,
        "entry": entry,
        "stopLoss": stop,
        "tp1": tp1,
        "tp2": tp2,
        "tp3": tp3,
        "risk": risk,
        "barTime": _bar_open_unix(signal.timestamp),
        "entryTime": _utc_stamp(signal.timestamp),
        "lastExitReason": None,
        "lastExitTime": None,
    }


def compute_signal(symbol: str) -> dict:
    """Run Dip Desk on recent Binance candles and return the open trade, if any."""
    from lab.strategy.dip_desk import DipDeskLongStrategy, DipDeskShortStrategy, MultiTimeframeData

    frames = {
        "15m": _frame(_history(symbol, "15m", 2500)),
        "1h": _frame(_history(symbol, "1h", 1000)),
        "4h": _frame(_history(symbol, "4h", 400)),
        "1d": _frame(_history(symbol, "1d", 120)),
    }
    mtf = MultiTimeframeData(frames["15m"], frames["1h"], frames["4h"], frames["1d"])
    candidates: list[tuple[datetime, dict, object | None]] = []
    for strategy, side in (
        (DipDeskLongStrategy(), "long"),
        (DipDeskShortStrategy(), "short"),
    ):
        prepared = strategy.prepare_mtf(mtf)
        signals = strategy.generate_signals_mtf(prepared)
        current, last_exit = _open_trade(signals)
        if current is not None and current.stop_loss is not None:
            packed = _pack(symbol, strategy.name, side, current)
            candidates.append((current.timestamp, packed, None))
        elif signals:
            latest = signals[-1]
            candidates.append((latest.timestamp, {}, last_exit or latest))

    if not candidates:
        return {
            "symbol": symbol,
            "active": False,
            "strategy": "dip_desk",
            "side": None,
            "entry": None,
            "stopLoss": None,
            "tp1": None,
            "tp2": None,
            "tp3": None,
            "risk": None,
            "barTime": None,
            "entryTime": None,
            "lastExitReason": None,
            "lastExitTime": None,
        }

    open_ones = [item for item in candidates if item[1]]
    if open_ones:
        open_ones.sort(key=lambda item: item[0])
        return open_ones[-1][1]

    last = max(candidates, key=lambda item: item[0])[2]
    reason = getattr(last, "exit_reason", None) if last is not None else None
    when = _utc_stamp(last.timestamp) if last is not None else None
    return {
        "symbol": symbol,
        "active": False,
        "strategy": "dip_desk",
        "side": None,
        "entry": None,
        "stopLoss": None,
        "tp1": None,
        "tp2": None,
        "tp3": None,
        "risk": None,
        "barTime": None,
        "entryTime": None,
        "lastExitReason": reason,
        "lastExitTime": when,
    }


def main() -> None:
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
