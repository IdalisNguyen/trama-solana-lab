"""Coingecko API client with rate limiting and retry logic."""

import asyncio
import logging
import time
import unicodedata
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from lab.coingecko.schemas import (
    MegafilterResponse,
    OHLCVDataPoint,
    OHLCVResponse,
    PoolData,
    PoolOHLCV,
    PoolResponse,
)
from lab.config import get_settings

logger = logging.getLogger(__name__)

STABLE_SYMBOLS = {
    "USDC", "USDT", "DAI", "BUSD", "TUSD", "USDP", "FRAX", "LUSD", "SUSD",
    "GUSD", "PYUSD", "USDG", "USD1", "JUPUSD", "CASH", "SYRUPUSDC",
    "USDS", "USD*", "FDUSD", "USDE", "SUSDE", "EURC", "EURT", "UXD",
    "USDH", "PAI", "HUSD", "OUSD", "MIM", "DOLA", "CRVUSD", "GHO",
    "AUSD", "USDY", "USDZ", "SLUSD", "92C",
}

STABLE_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
    "USDSwr9ApdHk5bvJKMjzff41FfuX8bSxdKcR81vJFCK",   # USDS
    "2b1kV6DkPAnxd5ixfnxCpjxmKwqjjaYmCZfHsFu24GXo",  # PYUSD
    "A1KLoBrKBde8Ty9qtNQUtq3C2ortoC3u7twggz7sZu1",   # USDG
}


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
        api_key: str | None = None,
        base_url: str | None = None,
        rate_limit_rpm: int | None = None,
    ):
        settings = get_settings()
        self.api_key = api_key or settings.coingecko_api_key
        self.base_url = base_url or settings.coingecko_base_url
        self.rate_limiter = RateLimiter(rate_limit_rpm or settings.coingecko_rate_limit_rpm)

        self._client: httpx.AsyncClient | None = None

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
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.ConnectError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )
    async def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make a rate-limited API request with retry logic for transient errors only."""
        await self.rate_limiter.acquire()

        response = await self.client.request(method, path, params=params)
        response.raise_for_status()
        return response.json()

    async def get_megafilter(
        self,
        networks: str = "solana",
        reserve_usd_min: float | None = None,
        reserve_usd_max: float | None = None,
        h24_volume_usd_min: float | None = None,
        page: int = 1,
        sort: str = "h24_volume_usd_desc",
        include: str = "base_token,quote_token,dex",
    ) -> MegafilterResponse:
        """
        Fetch pools using the megafilter endpoint.

        GET /onchain/pools/megafilter

        Note: API returns max 20 pools per page (fixed, per_page not supported).
        Valid sort values: h24_volume_usd_desc, reserve_in_usd_desc, etc.
        Valid filter params: reserve_in_usd_min, h24_volume_usd_min, etc.
        """
        settings = get_settings()

        params: dict[str, Any] = {
            "networks": networks,
            "page": page,
            "sort": sort,
            "include": include,
        }

        if reserve_usd_min is not None:
            params["reserve_in_usd_min"] = reserve_usd_min
        elif settings.universe_min_liquidity_usd > 0:
            params["reserve_in_usd_min"] = settings.universe_min_liquidity_usd

        if reserve_usd_max is not None:
            params["reserve_in_usd_max"] = reserve_usd_max
        elif settings.universe_max_liquidity_usd > 0:
            params["reserve_in_usd_max"] = settings.universe_max_liquidity_usd

        if h24_volume_usd_min is not None:
            params["h24_volume_usd_min"] = h24_volume_usd_min
        elif settings.universe_min_volume_24h_usd > 0:
            params["h24_volume_usd_min"] = settings.universe_min_volume_24h_usd

        data = await self._request("GET", "/onchain/pools/megafilter", params=params)
        return MegafilterResponse.model_validate(data)

    async def get_megafilter_all_pages(
        self,
        networks: str = "solana",
        reserve_usd_min: float | None = None,
        reserve_usd_max: float | None = None,
        h24_volume_usd_min: float | None = None,
        max_pools: int = 100,
        sort: str = "h24_volume_usd_desc",
        include: str = "base_token,quote_token,dex",
        exclude_stable_stable: bool = True,
    ) -> MegafilterResponse:
        """
        Fetch pools from multiple pages of megafilter.

        Args:
            networks: Network to filter (default: solana)
            reserve_usd_min: Minimum reserve in USD
            reserve_usd_max: Maximum reserve in USD (filters junk)
            h24_volume_usd_min: Minimum 24h volume in USD
            max_pools: Maximum pools to return
            sort: Sort order
            include: Related data to include
            exclude_stable_stable: Filter out stable-stable pairs

        Returns:
            Combined MegafilterResponse from all pages
        """
        settings = get_settings()
        max_reserve = (
            reserve_usd_max
            if reserve_usd_max is not None
            else settings.universe_max_liquidity_usd
        )

        all_pools = []
        all_included = []
        page = 1
        per_page = 20

        while len(all_pools) < max_pools:
            response = await self.get_megafilter(
                networks=networks,
                reserve_usd_min=reserve_usd_min,
                reserve_usd_max=reserve_usd_max,
                h24_volume_usd_min=h24_volume_usd_min,
                page=page,
                sort=sort,
                include=include,
            )

            if not response.data:
                break

            for pool in response.data:
                if not self._is_tradable_pool(
                    pool,
                    response,
                    exclude_stable_stable=exclude_stable_stable,
                    reserve_usd_max=max_reserve,
                ):
                    continue

                all_pools.append(pool)

                if len(all_pools) >= max_pools:
                    break

            if response.included:
                all_included.extend(response.included)

            if len(response.data) < per_page:
                break

            page += 1

        return MegafilterResponse(data=all_pools[:max_pools], included=all_included)

    @staticmethod
    def normalize_symbol(text: str) -> str:
        """NFKC-normalize and strip confusable look-alikes for symbol matching."""
        normalized = unicodedata.normalize("NFKC", text)
        cleaned = "".join(
            ch for ch in normalized
            if unicodedata.category(ch)[0] != "C"
        )
        return cleaned.upper().strip()

    def _is_stable_symbol(self, symbol: str) -> bool:
        """Check if a symbol looks like a stablecoin."""
        sym = self.normalize_symbol(symbol)
        if sym in STABLE_SYMBOLS:
            return True
        if sym.startswith("SYRUP") and "USD" in sym:
            return True
        if sym.startswith("USD") and len(sym) <= 6:
            return True
        return False

    def _is_stable_stable(self, name: str) -> bool:
        """Check if pool is stable-stable pair by name (Unicode-normalized)."""
        normalized = self.normalize_symbol(name)
        parts = [p for p in normalized.replace("/", " ").replace("-", " ").split() if p]
        if len(parts) >= 2 and parts[0] == parts[1]:
            # Identical pair names (incl. Unicode look-alike USDT/USDT fakes)
            return True
        stable_count = sum(1 for p in parts if self._is_stable_symbol(p))
        return stable_count >= 2

    def _is_tradable_pool(
        self,
        pool: Any,
        response: MegafilterResponse,
        exclude_stable_stable: bool = True,
        reserve_usd_max: float | None = None,
    ) -> bool:
        """Apply local sanity filters for junk / stable-stable pools."""
        attrs = pool.attributes

        if attrs.reserve_in_usd:
            try:
                reserve = float(attrs.reserve_in_usd)
            except (TypeError, ValueError):
                reserve = None
            if reserve is not None and reserve_usd_max and reserve > reserve_usd_max:
                logger.info(
                    "Skipping pool %s: reserve $%.0f exceeds max $%.0f",
                    attrs.name, reserve, reserve_usd_max,
                )
                return False

        if exclude_stable_stable and self._is_stable_stable(attrs.name):
            logger.info("Skipping stable-stable pool: %s", attrs.name)
            return False

        if exclude_stable_stable and pool.relationships:
            base_id = ""
            quote_id = ""
            if pool.relationships.base_token:
                base_id = pool.relationships.base_token.get("data", {}).get("id", "")
            if pool.relationships.quote_token:
                quote_id = pool.relationships.quote_token.get("data", {}).get("id", "")

            base_info = response.get_token_info(base_id) if base_id else None
            quote_info = response.get_token_info(quote_id) if quote_id else None

            base_sym = ""
            quote_sym = ""
            base_addr = ""
            quote_addr = ""
            if base_info:
                base_sym = base_info.attributes.get("symbol", "")
                base_addr = base_info.attributes.get("address", "")
            if quote_info:
                quote_sym = quote_info.attributes.get("symbol", "")
                quote_addr = quote_info.attributes.get("address", "")

            if (
                (self._is_stable_symbol(base_sym) and self._is_stable_symbol(quote_sym))
                or (base_addr in STABLE_MINTS and quote_addr in STABLE_MINTS)
            ):
                logger.info(
                    "Skipping stable-stable by token meta: %s/%s",
                    base_sym, quote_sym,
                )
                return False

        return True

    async def get_pool(self, pool_address: str, network: str = "solana") -> PoolData:
        """Fetch one pool snapshot.

        GET /onchain/networks/{network}/pools/{pool_address}
        """
        data = await self._request(
            "GET",
            f"/onchain/networks/{network}/pools/{pool_address}",
        )
        return PoolResponse.model_validate(data).data

    async def get_pool_ohlcv(
        self,
        pool_address: str,
        network: str = "solana",
        timeframe: str = "hour",
        aggregate: int = 4,
        limit: int = 1000,
        before_timestamp: int | None = None,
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
        before_timestamp: int | None = None,
        currency: str = "usd",
    ) -> OHLCVResponse:
        """
        Fetch minute-based OHLCV data for a pool.

        GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/minute

        Note: Minute data supports pagination with before_timestamp for 200+ days.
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
        limit: int = 183,
        before_timestamp: int | None = None,
        currency: str = "usd",
    ) -> OHLCVResponse:
        """
        Fetch daily OHLCV data for a pool.

        GET /onchain/networks/{network}/pools/{pool_address}/ohlcv/day

        Note: Daily candles are in UTC. API returns max 183 per page.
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
        min_timestamp: int | None = None,
        until_timestamp: int | None = None,
        drop_last_candle: bool = True,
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
            until_timestamp: First page starts before this time, so later bars are excluded
            drop_last_candle: Drop the still-forming candle (default: True)

        Returns:
            PoolOHLCV with all fetched data
        """
        all_data: list[OHLCVDataPoint] = []
        before_timestamp: int | None = until_timestamp

        while len(all_data) < max_candles:
            try:
                response = await self.get_pool_ohlcv(
                    pool_address=pool_address,
                    network=network,
                    timeframe=timeframe,
                    aggregate=aggregate,
                    limit=1000,
                    before_timestamp=before_timestamp,
                )
            except Exception as e:
                logger.warning(f"OHLCV fetch error for {pool_address}: {e}")
                break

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

        if drop_last_candle and unique_data:
            unique_data = unique_data[:-1]

        return PoolOHLCV(
            pool_address=pool_address,
            timeframe=f"{aggregate}h" if timeframe == "hour" else f"{aggregate}{timeframe}",
            data=unique_data,
        )

    async def fetch_full_15m_history(
        self,
        pool_address: str,
        network: str = "solana",
        max_candles: int = 50000,
        min_timestamp: int | None = None,
        until_timestamp: int | None = None,
        drop_last_candle: bool = True,
    ) -> PoolOHLCV:
        """
        Fetch complete 15m OHLCV history by paginating backwards.

        15m data supports pagination for 200+ days of history.

        Args:
            pool_address: The pool address
            network: Network name (default: solana)
            max_candles: Maximum candles to fetch
            min_timestamp: Stop fetching when reaching this timestamp
            until_timestamp: First page starts before this time, so later bars are excluded
            drop_last_candle: Drop the still-forming candle (default: True)

        Returns:
            PoolOHLCV with all fetched data
        """
        all_data: list[OHLCVDataPoint] = []
        before_timestamp: int | None = until_timestamp

        while len(all_data) < max_candles:
            try:
                response = await self.get_pool_ohlcv_minute(
                    pool_address=pool_address,
                    network=network,
                    aggregate=15,
                    limit=1000,
                    before_timestamp=before_timestamp,
                )
            except Exception as e:
                logger.warning(f"15m OHLCV fetch error for {pool_address}: {e}")
                break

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

        if drop_last_candle and unique_data:
            unique_data = unique_data[:-1]

        return PoolOHLCV(
            pool_address=pool_address,
            timeframe="15m",
            data=unique_data,
        )

    async def fetch_full_daily_history(
        self,
        pool_address: str,
        network: str = "solana",
        max_candles: int = 1000,
        min_timestamp: int | None = None,
        until_timestamp: int | None = None,
        drop_last_candle: bool = True,
    ) -> PoolOHLCV:
        """
        Fetch complete daily OHLCV history by paginating backwards.

        Args:
            pool_address: The pool address
            network: Network name (default: solana)
            max_candles: Maximum candles to fetch
            min_timestamp: Stop fetching when reaching this timestamp
            until_timestamp: First page starts before this time, so later bars are excluded
            drop_last_candle: Drop the still-forming candle (default: True)

        Returns:
            PoolOHLCV with all fetched data
        """
        all_data: list[OHLCVDataPoint] = []
        before_timestamp: int | None = until_timestamp

        while len(all_data) < max_candles:
            try:
                response = await self.get_pool_ohlcv_day(
                    pool_address=pool_address,
                    network=network,
                    limit=183,
                    before_timestamp=before_timestamp,
                )
            except Exception as e:
                logger.warning(f"Daily OHLCV fetch error for {pool_address}: {e}")
                break

            datapoints = response.to_datapoints()
            if not datapoints:
                break

            all_data.extend(datapoints)

            earliest = min(d.timestamp for d in datapoints)
            before_timestamp = earliest

            if min_timestamp and earliest <= min_timestamp:
                break

            if len(datapoints) < 183:
                break

        seen_timestamps: set[int] = set()
        unique_data: list[OHLCVDataPoint] = []
        for dp in all_data:
            if dp.timestamp not in seen_timestamps:
                seen_timestamps.add(dp.timestamp)
                unique_data.append(dp)

        unique_data.sort(key=lambda x: x.timestamp)

        if drop_last_candle and unique_data:
            unique_data = unique_data[:-1]

        return PoolOHLCV(
            pool_address=pool_address,
            timeframe="1d",
            data=unique_data,
        )

    async def fetch_multi_timeframe(
        self,
        pool_address: str,
        network: str = "solana",
        drop_last_candle: bool = True,
    ) -> dict[str, PoolOHLCV]:
        """
        Fetch all required timeframes for Dip Desk strategies.

        Returns dict with keys: "15m", "1h", "4h", "1d"

        All timeframes support pagination for full history.
        The last (still-forming) candle is dropped by default.
        """
        results: dict[str, PoolOHLCV] = {}

        results["15m"] = await self.fetch_full_15m_history(
            pool_address=pool_address,
            network=network,
            drop_last_candle=drop_last_candle,
        )

        results["1h"] = await self.fetch_full_ohlcv_history(
            pool_address=pool_address,
            network=network,
            timeframe="hour",
            aggregate=1,
            max_candles=5000,
            drop_last_candle=drop_last_candle,
        )

        results["4h"] = await self.fetch_full_ohlcv_history(
            pool_address=pool_address,
            network=network,
            timeframe="hour",
            aggregate=4,
            max_candles=2000,
            drop_last_candle=drop_last_candle,
        )

        results["1d"] = await self.fetch_full_daily_history(
            pool_address=pool_address,
            network=network,
            drop_last_candle=drop_last_candle,
        )

        return results
