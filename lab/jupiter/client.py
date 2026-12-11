"""Jupiter API client for getting swap quotes (no execution)."""

import asyncio
import time
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)


class QuoteResult(BaseModel):
    """Result of a Jupiter quote request."""

    input_mint: str
    output_mint: str
    input_amount: int
    output_amount: int

    price_impact_pct: float

    other_amount_threshold: int
    swap_mode: str
    slippage_bps: int

    route_plan: list[dict[str, Any]]

    @property
    def effective_price(self) -> Decimal:
        """Calculate the effective price (output per input)."""
        if self.input_amount == 0:
            return Decimal(0)
        return Decimal(self.output_amount) / Decimal(self.input_amount)

    @property
    def price_impact_decimal(self) -> Decimal:
        """Get price impact as a decimal."""
        return Decimal(str(self.price_impact_pct)) / Decimal(100)


class RateLimiter:
    """Simple rate limiter for Jupiter API (max ~0.5 req/s recommended)."""

    def __init__(self, requests_per_second: float = 0.5):
        self.min_interval = 1.0 / requests_per_second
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


USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL_MINT = "So11111111111111111111111111111111111111112"

KNOWN_DECIMALS = {
    USDC_MINT: 6,
    SOL_MINT: 9,
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263": 5,  # BONK
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN": 6,  # JUP
    "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R": 6,  # RAY
    "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE": 6,  # ORCA
    "cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij": 8,  # cbBTC
    "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn": 6,  # PUMP
}


class JupiterClient:
    """
    Async client for Jupiter quote API.

    This is a QUOTE-ONLY client. It never signs or sends transactions.
    Used to validate execution feasibility and estimate real slippage/price impact.
    """

    def __init__(
        self,
        base_url: str = "https://lite-api.jup.ag",
        requests_per_second: float = 0.5,
    ):
        self.base_url = base_url
        self.rate_limiter = RateLimiter(requests_per_second)
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "JupiterClient":
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"Accept": "application/json"},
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
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    async def get_quote(
        self,
        input_mint: str,
        output_mint: str,
        amount: int,
        slippage_bps: int = 50,
        swap_mode: str = "ExactIn",
    ) -> QuoteResult:
        """
        Get a swap quote from Jupiter.

        Args:
            input_mint: Input token mint address
            output_mint: Output token mint address
            amount: Amount in smallest unit (lamports for SOL, etc.)
            slippage_bps: Slippage tolerance in basis points
            swap_mode: "ExactIn" or "ExactOut"

        Returns:
            QuoteResult with quote details

        Note:
            This is QUOTE ONLY - no transaction is created or signed.
        """
        await self.rate_limiter.acquire()

        params = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": str(amount),
            "slippageBps": slippage_bps,
            "swapMode": swap_mode,
        }

        response = await self.client.get("/swap/v1/quote", params=params)
        response.raise_for_status()

        data = response.json()

        return QuoteResult(
            input_mint=data["inputMint"],
            output_mint=data["outputMint"],
            input_amount=int(data["inAmount"]),
            output_amount=int(data["outAmount"]),
            price_impact_pct=float(data.get("priceImpactPct", 0)),
            other_amount_threshold=int(data.get("otherAmountThreshold", 0)),
            swap_mode=data.get("swapMode", swap_mode),
            slippage_bps=slippage_bps,
            route_plan=data.get("routePlan", []),
        )

    async def get_usdc_to_token_quote(
        self,
        token_mint: str,
        usdc_amount: float,
        token_decimals: int = 9,
        slippage_bps: int = 50,
    ) -> QuoteResult:
        """
        Get a quote for buying a token with USDC.

        Args:
            token_mint: The token to buy
            usdc_amount: Amount in USDC (e.g., 1000.0 for $1000)
            token_decimals: Decimals of the target token
            slippage_bps: Slippage tolerance in basis points

        Returns:
            QuoteResult with quote details
        """
        usdc_smallest = int(usdc_amount * 1_000_000)

        return await self.get_quote(
            input_mint=USDC_MINT,
            output_mint=token_mint,
            amount=usdc_smallest,
            slippage_bps=slippage_bps,
        )

    async def get_token_to_usdc_quote(
        self,
        token_mint: str,
        token_amount: float,
        token_decimals: int = 9,
        slippage_bps: int = 50,
    ) -> QuoteResult:
        """
        Get a quote for selling a token for USDC.

        Args:
            token_mint: The token to sell
            token_amount: Amount in token units (not smallest)
            token_decimals: Decimals of the token
            slippage_bps: Slippage tolerance in basis points

        Returns:
            QuoteResult with quote details
        """
        token_smallest = int(token_amount * (10 ** token_decimals))

        return await self.get_quote(
            input_mint=token_mint,
            output_mint=USDC_MINT,
            amount=token_smallest,
            slippage_bps=slippage_bps,
        )


class ExecutionChecker:
    """
    Checks execution feasibility by comparing candle prices with Jupiter quotes.

    This module is for PAPER TRADING validation only.
    It never signs or sends any transactions.
    """

    def __init__(self, jupiter_client: JupiterClient):
        self.jupiter = jupiter_client

    async def check_entry(
        self,
        token_mint: str,
        candle_price: float,
        position_size_usdc: float,
        token_decimals: int = 9,
    ) -> dict[str, Any]:
        """
        Compare an entry signal price with real Jupiter quote.

        Args:
            token_mint: Token to trade
            candle_price: Price from candle data (in USD)
            position_size_usdc: Position size in USDC
            token_decimals: Token decimals (default 9 for SOL-like)

        Returns:
            Dict with comparison results
        """
        try:
            quote = await self.jupiter.get_usdc_to_token_quote(
                token_mint=token_mint,
                usdc_amount=position_size_usdc,
                token_decimals=token_decimals,
            )

            tokens_received = quote.output_amount / (10 ** token_decimals)
            if tokens_received > 0:
                jupiter_price = position_size_usdc / tokens_received
            else:
                jupiter_price = candle_price

            price_diff_pct = ((jupiter_price - candle_price) / candle_price) * 100

            return {
                "direction": "entry",
                "candle_price": candle_price,
                "jupiter_price": jupiter_price,
                "price_diff_pct": price_diff_pct,
                "price_impact_pct": quote.price_impact_pct,
                "position_size_usdc": position_size_usdc,
                "tokens_received": tokens_received,
                "token_decimals": token_decimals,
                "is_executable": abs(price_diff_pct) < 2.0,
            }
        except Exception as e:
            return {
                "direction": "entry",
                "candle_price": candle_price,
                "jupiter_price": None,
                "price_diff_pct": None,
                "price_impact_pct": None,
                "position_size_usdc": position_size_usdc,
                "error": str(e),
                "is_executable": False,
            }

    async def check_exit(
        self,
        token_mint: str,
        candle_price: float,
        token_amount: float,
        token_decimals: int = 9,
    ) -> dict[str, Any]:
        """
        Compare an exit signal price with real Jupiter quote.

        Args:
            token_mint: Token to sell
            candle_price: Price from candle data (in USD)
            token_amount: Amount of tokens to sell
            token_decimals: Token decimals (default 9 for SOL-like)

        Returns:
            Dict with comparison results
        """
        try:
            quote = await self.jupiter.get_token_to_usdc_quote(
                token_mint=token_mint,
                token_amount=token_amount,
                token_decimals=token_decimals,
            )

            usdc_received = quote.output_amount / 1_000_000
            if token_amount > 0:
                jupiter_price = usdc_received / token_amount
            else:
                jupiter_price = candle_price

            price_diff_pct = ((jupiter_price - candle_price) / candle_price) * 100

            return {
                "direction": "exit",
                "candle_price": candle_price,
                "jupiter_price": jupiter_price,
                "price_diff_pct": price_diff_pct,
                "price_impact_pct": quote.price_impact_pct,
                "token_amount": token_amount,
                "usdc_received": usdc_received,
                "token_decimals": token_decimals,
                "is_executable": abs(price_diff_pct) < 2.0,
            }
        except Exception as e:
            return {
                "direction": "exit",
                "candle_price": candle_price,
                "jupiter_price": None,
                "price_diff_pct": None,
                "price_impact_pct": None,
                "token_amount": token_amount,
                "error": str(e),
                "is_executable": False,
            }

    async def check_execution(
        self,
        token_mint: str,
        candle_price: float,
        position_size_usdc: float,
        is_entry: bool = True,
        token_decimals: int = 9,
    ) -> dict[str, Any]:
        """
        Compare a candle-based signal price with real Jupiter quote.

        Args:
            token_mint: Token to trade
            candle_price: Price from candle data (in USD)
            position_size_usdc: Position size in USDC (for entry)
            is_entry: True for entry (buying), False for exit (selling)
            token_decimals: Token decimals

        Returns:
            Dict with comparison results
        """
        if is_entry:
            return await self.check_entry(
                token_mint=token_mint,
                candle_price=candle_price,
                position_size_usdc=position_size_usdc,
                token_decimals=token_decimals,
            )
        else:
            token_amount = position_size_usdc / candle_price
            return await self.check_exit(
                token_mint=token_mint,
                candle_price=candle_price,
                token_amount=token_amount,
                token_decimals=token_decimals,
            )
