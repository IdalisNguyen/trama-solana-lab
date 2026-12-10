"""Tests for the local dashboard server. No network and no API key."""

import asyncio
import json
import threading
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer

import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from lab.coingecko.schemas import PoolData
from lab.db.models import DashboardSignal
from lab.strategy.dip_desk import replay_short_trail
from serve_dashboard import Handler, _short_trail, _tickers


def _use_memory_db(monkeypatch) -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    DashboardSignal.__table__.create(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    @contextmanager
    def session_scope():
        db = factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    monkeypatch.setattr("serve_dashboard.get_session", session_scope)
    monkeypatch.setattr("serve_dashboard._ensure_table", lambda: None)


def test_a_closed_browser_does_not_raise() -> None:
    class _Pipe:
        def write(self, body: bytes) -> None:
            raise BrokenPipeError

    handler = Handler.__new__(Handler)
    handler.wfile = _Pipe()
    handler.send_response = lambda status: None
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None

    handler._json(200, {"ok": True})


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


def test_saved_signal_can_be_hidden_and_applied_again(monkeypatch) -> None:
    _use_memory_db(monkeypatch)
    from serve_dashboard import _fvg, list_signals, remember_signal, set_signal_applied

    class _Signal:
        metadata = {
            "zone_lo": 50031.0,
            "zone_hi": 50147.0,
            "zone_type": "FVG",
            "zone_valid_from": "2026-12-10T02:00:00",
        }

    zone = _fvg(_Signal())
    assert zone is not None
    assert zone["type"] == "FVG"
    assert zone["lo"] == 50031.0
    assert zone["time"] is not None

    first = remember_signal({
        "symbol": "BTC",
        "active": True,
        "side": "short",
        "entryTime": "2026-12-10T02:00:00+00:00",
        "entry": 48953.04,
    })
    assert first["applied"] is True
    assert set_signal_applied(first["id"], False)["applied"] is False

    refreshed = remember_signal({
        "symbol": "BTC",
        "active": True,
        "side": "short",
        "entryTime": "2026-12-10T02:00:00+00:00",
        "entry": 48953.04,
        "stopLoss": 50976.92,
    })
    assert refreshed["applied"] is False
    assert refreshed["stopLoss"] == 50976.92

    older = remember_signal({
        "symbol": "BTC",
        "active": True,
        "side": "short",
        "entryTime": "2026-12-09T02:00:00+00:00",
        "entry": 47000.0,
    })
    assert older["applied"] is True
    shown = {row["id"]: row["applied"] for row in list_signals("BTC")}
    assert shown[older["id"]] is True
    assert shown[first["id"]] is False

    set_signal_applied(first["id"], True)
    shown = {row["id"]: row["applied"] for row in list_signals("BTC")}
    assert shown[first["id"]] is True
    assert shown[older["id"]] is False


def test_signal_list_http_dismiss_and_apply(monkeypatch) -> None:
    _use_memory_db(monkeypatch)
    from serve_dashboard import remember_signal

    saved = remember_signal({
        "symbol": "ETH",
        "active": True,
        "side": "long",
        "entryTime": "2026-12-10T03:00:00+00:00",
        "entry": 1400.0,
    })
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/signals?symbol=ETH") as response:
            rows = json.loads(response.read())
        assert rows[0]["id"] == saved["id"]
        assert rows[0]["applied"] is True

        request = urllib.request.Request(
            f"http://{host}:{port}/api/signals",
            data=json.dumps({"id": saved["id"], "applied": False}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request) as response:
            hidden = json.loads(response.read())
        assert hidden["applied"] is False

        with urllib.request.urlopen(f"http://{host}:{port}/api/signals?symbol=ETH") as response:
            rows = json.loads(response.read())
        assert rows[0]["applied"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_closing_a_signal_releases_it_on_the_next_scan(monkeypatch) -> None:
    _use_memory_db(monkeypatch)
    from serve_dashboard import close_signal, compute_signal, remember_signal

    saved = remember_signal({
        "symbol": "BTC",
        "active": True,
        "side": "short",
        "entryTime": "2026-12-10T02:00:00+00:00",
        "entry": 48953.04,
    })
    closed = close_signal(saved["id"])
    assert closed["closed"] is True
    assert closed["applied"] is False

    seen: dict[str, dict | None] = {}

    class _Strategy:
        name = "dip_desk_short"

        def prepare_mtf(self, mtf: object) -> dict:
            return {}

        def generate_signals_mtf(self, prepared: dict, release_at: dict | None = None) -> list:
            seen["release"] = release_at
            return []

    class _Long(_Strategy):
        name = "dip_desk_long"

    async def frames(address: str) -> dict:
        empty = pd.DataFrame()
        return {"15m": empty, "1h": empty, "4h": empty, "1d": empty}

    monkeypatch.setattr("lab.strategy.dip_desk.DipDeskShortStrategy", _Strategy)
    monkeypatch.setattr("lab.strategy.dip_desk.DipDeskLongStrategy", _Long)
    monkeypatch.setattr("lab.strategy.dip_desk.MultiTimeframeData", lambda *args, **kwargs: object())
    monkeypatch.setattr("serve_dashboard._strategy_frames", frames)

    result = compute_signal("BTC")

    assert result["active"] is False
    release = seen["release"]
    assert release is not None
    assert datetime(2026, 12, 10, 2, 0) in release
