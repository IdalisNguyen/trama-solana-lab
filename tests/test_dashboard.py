"""Tests for the local dashboard server. No network and no API key."""

import asyncio
import json
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer

import pandas as pd

from lab.coingecko.schemas import PoolData
from lab.strategy.dip_desk import replay_short_trail
from serve_dashboard import Handler, _short_trail, _tickers


def test_short_trail_uses_the_shared_replay() -> None:
    start = datetime(2026, 12, 10, 1, 30, tzinfo=UTC)
    entry_time = start + timedelta(minutes=15)
    frame = pd.DataFrame(
        {
            "timestamp": [start, start + timedelta(minutes=15), start + timedelta(minutes=30)],
            "high": [111.0, 109.0, 95.0],
            "low": [100.0, 90.0, 88.0],
        }
    )

    stop, trailing, best_r = _short_trail(frame, entry_time, 100.0, 110.0, 10.0)
    shared = replay_short_trail(
        [(109.0, 90.0), (95.0, 88.0)],
        entry=100.0,
        initial_stop=110.0,
        risk=10.0,
    )

    assert (stop, trailing, best_r) == (shared.stop, shared.trailing, shared.best_r)
    assert stop == 98.0
    assert trailing is True


def test_server_serves_the_chart_and_hides_the_repo() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/") as response:
            body = response.read().decode()
            assert response.status == 200
            assert "Data powered by Coingecko API" in body
            assert "text/html" in response.headers["Content-Type"]

        for path in ("/.env", "/lab/config.py", "/api/missing"):
            try:
                urllib.request.urlopen(f"http://{host}:{port}{path}")
                raise AssertionError(path)
            except urllib.error.HTTPError as exc:
                assert exc.code == 404

        for path in (
            "/api/klines?symbol=DOGE&interval=15m",
            "/api/klines?symbol=BTC&interval=2m",
            "/api/tickers?symbols=DOGE",
        ):
            try:
                urllib.request.urlopen(f"http://{host}:{port}{path}")
                raise AssertionError(path)
            except urllib.error.HTTPError as exc:
                assert exc.code == 400
                payload = json.loads(exc.read())
                assert "error" in payload
    finally:
        server.shutdown()
        server.server_close()


def test_tickers_call_the_public_pool_method(monkeypatch) -> None:
    seen: dict[str, str] = {}

    class _Hours:
        def to_datapoints(self) -> list:
            return []

    class _Client:
        def __init__(self, *args: object, **kwargs: object) -> None:
            pass

        async def __aenter__(self) -> "_Client":
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def get_pool(self, address: str, network: str = "solana") -> PoolData:
            seen["address"] = address
            seen["network"] = network
            return PoolData.model_validate(
                {
                    "id": "solana_pool",
                    "type": "pool",
                    "attributes": {
                        "name": "cbBTC / USDC",
                        "address": address,
                        "base_token_price_usd": "48000",
                        "reserve_in_usd": "2900000",
                        "price_change_percentage": {"h24": "0.7"},
                        "volume_usd": {"h24": "14000000"},
                    },
                }
            )

        async def get_pool_ohlcv(self, *args: object, **kwargs: object) -> _Hours:
            return _Hours()

        async def _request(self, *args: object, **kwargs: object) -> dict:
            raise AssertionError("tickers must call get_pool(), not _request()")

    monkeypatch.setattr("serve_dashboard.CoingeckoClient", _Client)
    rows = asyncio.run(_tickers(["BTC"]))

    assert seen["network"] == "solana"
    assert seen["address"]
    assert rows[0]["symbol"] == "BTC"
    assert rows[0]["last"] == 48000.0
    assert rows[0]["reserve"] == 2900000.0
