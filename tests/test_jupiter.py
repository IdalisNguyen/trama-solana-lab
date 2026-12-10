"""Tests for Jupiter client with mocked responses."""

import pytest
import respx
import httpx

from lab.jupiter import JupiterClient, QuoteResult
from lab.jupiter.client import ExecutionChecker, USDC_MINT


class TestQuoteResult:
    """Test QuoteResult model."""

    def test_effective_price_calculation(self, mock_jupiter_quote_response: dict) -> None:
        """Test effective price calculation."""
        quote = QuoteResult(
            input_mint=mock_jupiter_quote_response["inputMint"],
            output_mint=mock_jupiter_quote_response["outputMint"],
            input_amount=int(mock_jupiter_quote_response["inAmount"]),
            output_amount=int(mock_jupiter_quote_response["outAmount"]),
            price_impact_pct=float(mock_jupiter_quote_response["priceImpactPct"]),
            other_amount_threshold=int(mock_jupiter_quote_response["otherAmountThreshold"]),
            swap_mode=mock_jupiter_quote_response["swapMode"],
            slippage_bps=50,
            route_plan=mock_jupiter_quote_response["routePlan"],
        )
        
        assert quote.effective_price > 0
        assert quote.price_impact_pct == 0.01


@respx.mock
@pytest.mark.asyncio
class TestJupiterClient:
    """Test Jupiter client with mocked HTTP responses."""

    async def test_get_quote(self, mock_jupiter_quote_response: dict) -> None:
        """Test fetching a swap quote."""
        respx.get("https://lite-api.jup.ag/swap/v1/quote").mock(
            return_value=httpx.Response(200, json=mock_jupiter_quote_response)
        )
        
        async with JupiterClient() as client:
            quote = await client.get_quote(
                input_mint=USDC_MINT,
                output_mint="So11111111111111111111111111111111111111112",
                amount=1_000_000_000,
            )
        
        assert quote.input_mint == USDC_MINT
        assert quote.output_amount > 0
        assert len(quote.route_plan) > 0

    async def test_get_usdc_quote_buy(self, mock_jupiter_quote_response: dict) -> None:
        """Test getting a quote to buy tokens with USDC."""
        respx.get("https://lite-api.jup.ag/swap/v1/quote").mock(
            return_value=httpx.Response(200, json=mock_jupiter_quote_response)
        )
        
        async with JupiterClient() as client:
            quote = await client.get_usdc_quote(
                token_mint="So11111111111111111111111111111111111111112",
                usdc_amount=1000.0,
                is_buy=True,
            )
        
        assert quote.input_mint == USDC_MINT
        assert quote.output_mint == "So11111111111111111111111111111111111111112"


@respx.mock
@pytest.mark.asyncio
class TestExecutionChecker:
    """Test execution feasibility checker."""

    async def test_check_execution(self, mock_jupiter_quote_response: dict) -> None:
        """Test execution check with mocked quote."""
        respx.get("https://lite-api.jup.ag/swap/v1/quote").mock(
            return_value=httpx.Response(200, json=mock_jupiter_quote_response)
        )
        
        async with JupiterClient() as client:
            checker = ExecutionChecker(client)
            
            result = await checker.check_execution(
                token_mint="So11111111111111111111111111111111111111112",
                candle_price=150.0,
                position_size_usdc=1000.0,
                is_entry=True,
            )
        
        assert "candle_price" in result
        assert "jupiter_price" in result
        assert "price_diff_pct" in result
        assert "is_executable" in result

    async def test_check_execution_handles_error(self) -> None:
        """Test execution check handles API errors gracefully."""
        respx.get("https://lite-api.jup.ag/swap/v1/quote").mock(
            return_value=httpx.Response(500, text="Internal Server Error")
        )
        
        async with JupiterClient() as client:
            checker = ExecutionChecker(client)
            
            result = await checker.check_execution(
                token_mint="So11111111111111111111111111111111111111112",
                candle_price=150.0,
                position_size_usdc=1000.0,
            )
        
        assert result["is_executable"] is False
        assert "error" in result
