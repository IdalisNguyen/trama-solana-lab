"""Coingecko API client with rate limiting and retry logic."""

import asyncio
import time
from typing import Any, Optional

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from lab.config import get_settings
from lab.coingecko.schemas import (
    MegafilterResponse,
    OHLCVResponse,
    PoolOHLCV,
    OHLCVDataPoint,
)


class RateLimiter:
    """Simple rate limiter for API calls."""

    def __init__(self, requests_per_minute: int):
        self.requests_per_minute = requests_per_minute
        self.min_interval = 60.0 / requests_per_minute
        self.last_request_time = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until a request slot is available."""
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_request_time
            if elapsed < self.min_interval:
                await asyncio.sleep(self.min_interval - elapsed)
            self.last_request_time = time.monotonic()


class CoingeckoClient:
    """Async client for Coingecko onchain API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        rate_limit_rpm: Optional[int] = None,
    ):
        settings = get_settings()
        self.api_key = api_key or settings.coingecko_api_key
        self.base_url = base_url or settings.coingecko_base_url
        self.rate_limiter = RateLimiter(rate_limit_rpm or settings.coingecko_rate_limit_rpm)
        
        self._client: Optional[httpx.AsyncClient] = None

    async def __aenter__(self) -> "CoingeckoClient":
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "x-cg-pro-api-key": self.api_key,
                "Accept": "application/json",
            },
            timeout=30.0,
        )
        return self

    async def __aexit__(self, *args: Any) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Client not initialized. Use 'async with' context manager.")
        return self._client

    @retry(
        retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.TimeoutException)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Make a rate-limited API request with retry logic."""
        await self.rate_limiter.acquire()
        
        response = await self.client.request(method, path, params=params)
        response.raise_for_status()
        return response.json()

    async def get_megafilter(
        self,
        networks: str = "solana",
        min_reserve_usd: Optional[float] = None,
        min_volume_24h_usd: Optional[float] = None,
        page: int = 1,
        per_page: int = 50,
        sort: str = "h24_volume_usd_liquidity_desc",
        include: str = "base_token,quote_token,dex",
    ) -> MegafilterResponse:
        """
        Fetch pools using the megafilter endpoint.
        
        GET /onchain/pools/megafilter
        """
        settings = get_settings()
        
        params: dict[str, Any] = {
            "networks": networks,
            "page": page,
            "per_page": per_page,
            "sort": sort,
            "include": include,
        }
        
        if min_reserve_usd is not None:
            params["min_reserve_in_usd"] = min_reserve_usd
        elif settings.universe_min_liquidity_usd > 0:
            params["min_reserve_in_usd"] = settings.universe_min_liquidity_usd
            
        if min_volume_24h_usd is not None:
            params["min_h24_volume_usd"] = min_volume_24h_usd
        elif settings.universe_min_volume_24h_usd > 0:
            params["min_h24_volume_usd"] = settings.universe_min_volume_24h_usd

        data = await self._request("GET", "/onchain/pools/megafilter", params=params)
        return MegafilterResponse.model_validate(data)

    async def get_pool_ohlcv(
        self,
        pool_address: str,
        network: str = "solana",
        timeframe: str = "hour",
        aggregate: int = 4,
        limit: int = 1000,
        before_timestamp: Optional[int] = None,
        currency: str = "usd",
    ) -> OHLCVResponse:
        """
        Fetch OHLCV data for a pool.
        
        GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/{timeframe}
        """
        path = f"/onchain/networks/{network}/pools/{pool_address}/ohlcv/{timeframe}"
        
        params: dict[str, Any] = {
            "aggregate": aggregate,
            "limit": limit,
            "currency": currency,
        }
        
        if before_timestamp is not None:
            params["before_timestamp"] = before_timestamp

        data = await self._request("GET", path, params=params)
        return OHLCVResponse.model_validate(data)

    async def get_pool_ohlcv_minute(
        self,
        pool_address: str,
        network: str = "solana",
        aggregate: int = 15,
        limit: int = 1000,
        before_timestamp: Optional[int] = None,
        currency: str = "usd",
    ) -> OHLCVResponse:
        """
        Fetch minute-based OHLCV data for a pool.
        
        GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/minute
        
        Note: Minute data has limited history (~1-2 weeks typically).
        """
        path = f"/onchain/networks/{network}/pools/{pool_address}/ohlcv/minute"
        
        params: dict[str, Any] = {
            "aggregate": aggregate,
            "limit": limit,
            "currency": currency,
        }
        
        if before_timestamp is not None:
            params["before_timestamp"] = before_timestamp

        data = await self._request("GET", path, params=params)
        return OHLCVResponse.model_validate(data)

    async def get_pool_ohlcv_day(
        self,
        pool_address: str,
        network: str = "solana",
        limit: int = 365,
        before_timestamp: Optional[int] = None,
        currency: str = "usd",
    ) -> OHLCVResponse:
        """
        Fetch daily OHLCV data for a pool.
        
        GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/day
        
        Note: Daily candles are in UTC.
        """
        path = f"/onchain/networks/{network}/pools/{pool_address}/ohlcv/day"
        
        params: dict[str, Any] = {
            "limit": limit,
            "currency": currency,
        }
        
        if before_timestamp is not None:
            params["before_timestamp"] = before_timestamp

        data = await self._request("GET", path, params=params)
        return OHLCVResponse.model_validate(data)

    async def fetch_full_ohlcv_history(
        self,
        pool_address: str,
        network: str = "solana",
        timeframe: str = "hour",
        aggregate: int = 4,
        max_candles: int = 5000,
        min_timestamp: Optional[int] = None,
    ) -> PoolOHLCV:
        """
        Fetch complete OHLCV history by paginating backwards.
        
        Args:
            pool_address: The pool address
            network: Network name (default: solana)
            timeframe: Base timeframe (default: hour)
            aggregate: Aggregation factor (default: 4 for 4h candles)
            max_candles: Maximum candles to fetch
            min_timestamp: Stop fetching when reaching this timestamp
        
        Returns:
            PoolOHLCV with all fetched data
        """
        all_data: list[OHLCVDataPoint] = []
        before_timestamp: Optional[int] = None
        
        while len(all_data) < max_candles:
            response = await self.get_pool_ohlcv(
                pool_address=pool_address,
                network=network,
                timeframe=timeframe,
                aggregate=aggregate,
                limit=1000,
                before_timestamp=before_timestamp,
            )
            
            datapoints = response.to_datapoints()
            if not datapoints:
                break
            
            all_data.extend(datapoints)
            
            earliest = min(d.timestamp for d in datapoints)
            before_timestamp = earliest
            
            if min_timestamp and earliest <= min_timestamp:
                break
            
            if len(datapoints) < 1000:
                break
        
        seen_timestamps: set[int] = set()
        unique_data: list[OHLCVDataPoint] = []
        for dp in all_data:
            if dp.timestamp not in seen_timestamps:
                seen_timestamps.add(dp.timestamp)
                unique_data.append(dp)
        
        unique_data.sort(key=lambda x: x.timestamp)
        
        return PoolOHLCV(
            pool_address=pool_address,
            timeframe=f"{aggregate}h" if timeframe == "hour" else f"{aggregate}{timeframe}",
            data=unique_data,
        )

    async def fetch_multi_timeframe(
        self,
        pool_address: str,
        network: str = "solana",
    ) -> dict[str, PoolOHLCV]:
        """
        Fetch all required timeframes for Dip Desk strategies.
        
        Returns dict with keys: "15m", "1h", "4h", "1d"
        
        Note: 15m data has limited history (~1-2 weeks on Coingecko).
        This affects the effective backtest window.
        """
        results: dict[str, PoolOHLCV] = {}
        
        try:
            response_15m = await self.get_pool_ohlcv_minute(
                pool_address=pool_address,
                network=network,
                aggregate=15,
                limit=1000,
            )
            results["15m"] = PoolOHLCV(
                pool_address=pool_address,
                timeframe="15m",
                data=response_15m.to_datapoints(),
            )
        except Exception:
            results["15m"] = PoolOHLCV(pool_address=pool_address, timeframe="15m", data=[])
        
        response_1h = await self.fetch_full_ohlcv_history(
            pool_address=pool_address,
            network=network,
            timeframe="hour",
            aggregate=1,
            max_candles=500,
        )
        results["1h"] = response_1h
        
        response_4h = await self.fetch_full_ohlcv_history(
            pool_address=pool_address,
            network=network,
            timeframe="hour",
            aggregate=4,
            max_candles=500,
        )
        results["4h"] = response_4h
        
        try:
            response_1d = await self.get_pool_ohlcv_day(
                pool_address=pool_address,
                network=network,
                limit=365,
            )
            results["1d"] = PoolOHLCV(
                pool_address=pool_address,
                timeframe="1d",
                data=response_1d.to_datapoints(),
            )
        except Exception:
            results["1d"] = PoolOHLCV(pool_address=pool_address, timeframe="1d", data=[])
        
        return results
