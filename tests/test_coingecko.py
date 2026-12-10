"""Tests for Coingecko client with mocked responses."""

import pytest
import respx
import httpx

from lab.coingecko import CoingeckoClient, MegafilterResponse, OHLCVResponse


class TestCoingeckoSchemas:
    """Test Coingecko response schema parsing."""

    def test_megafilter_response_parsing(self, mock_megafilter_response: dict) -> None:
        """Test parsing megafilter API response."""
        response = MegafilterResponse.model_validate(mock_megafilter_response)
        
        assert len(response.data) == 2
        
        pool1 = response.data[0]
        assert pool1.attributes.name == "SOL / USDC"
        assert pool1.attributes.address == "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"
        assert pool1.get_dex_id() == "raydium"
        
        assert pool1.attributes.reserve_in_usd == "10000000.0"
        assert pool1.attributes.volume_usd["h24"] == "5000000.0"

    def test_megafilter_token_extraction(self, mock_megafilter_response: dict) -> None:
        """Test extracting token info from megafilter response."""
        response = MegafilterResponse.model_validate(mock_megafilter_response)
        
        sol_token = response.get_token_info("solana_So11111111111111111111111111111111111111112")
        assert sol_token is not None
        assert sol_token.attributes["symbol"] == "SOL"

    def test_ohlcv_response_parsing(self, mock_ohlcv_response: dict) -> None:
        """Test parsing OHLCV API response."""
        response = OHLCVResponse.model_validate(mock_ohlcv_response)
        
        assert response.data.id == "test_pool"
        assert len(response.data.attributes.ohlcv_list) == 100

    def test_ohlcv_to_datapoints(self, mock_ohlcv_response: dict) -> None:
        """Test converting OHLCV response to datapoints."""
        response = OHLCVResponse.model_validate(mock_ohlcv_response)
        datapoints = response.to_datapoints()
        
        assert len(datapoints) == 100
        
        dp = datapoints[0]
        assert dp.timestamp > 0
        assert dp.open > 0
        assert dp.high >= dp.low
        assert dp.volume > 0


@respx.mock
@pytest.mark.asyncio
class TestCoingeckoClient:
    """Test Coingecko client with mocked HTTP responses."""

    async def test_get_megafilter(self, mock_megafilter_response: dict) -> None:
        """Test fetching megafilter data."""
        respx.get(
            "https://pro-api.coingecko.com/api/v3/onchain/pools/megafilter"
        ).mock(return_value=httpx.Response(200, json=mock_megafilter_response))
        
        async with CoingeckoClient(api_key="test_key") as client:
            response = await client.get_megafilter(networks="solana")
        
        assert len(response.data) == 2
        assert response.data[0].attributes.name == "SOL / USDC"

    async def test_get_pool_ohlcv(self, mock_ohlcv_response: dict) -> None:
        """Test fetching OHLCV data for a pool."""
        pool_address = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"
        
        respx.get(
            f"https://pro-api.coingecko.com/api/v3/onchain/networks/solana/pools/{pool_address}/ohlcv/hour"
        ).mock(return_value=httpx.Response(200, json=mock_ohlcv_response))
        
        async with CoingeckoClient(api_key="test_key") as client:
            response = await client.get_pool_ohlcv(
                pool_address=pool_address,
                aggregate=4,
            )
        
        assert response.data.id == "test_pool"
        datapoints = response.to_datapoints()
        assert len(datapoints) == 100

    async def test_rate_limiting(self, mock_megafilter_response: dict) -> None:
        """Test that rate limiter delays requests."""
        import time
        
        respx.get(
            "https://pro-api.coingecko.com/api/v3/onchain/pools/megafilter"
        ).mock(return_value=httpx.Response(200, json=mock_megafilter_response))
        
        async with CoingeckoClient(api_key="test_key", rate_limit_rpm=60) as client:
            start = time.monotonic()
            
            await client.get_megafilter(networks="solana")
            await client.get_megafilter(networks="solana")
            
            elapsed = time.monotonic() - start
            
            assert elapsed >= 0.9, f"Rate limiter should delay ~1s, got {elapsed}s"


@respx.mock
async def test_get_pool(mock_megafilter_response: dict) -> None:
    """The public pool snapshot must not depend on the private request helper."""
    pool = mock_megafilter_response["data"][0]
    address = pool["attributes"]["address"]
    route = respx.get(
        f"https://pro-api.coingecko.com/api/v3/onchain/networks/solana/pools/{address}"
    ).mock(return_value=httpx.Response(200, json={"data": pool}))

    async with CoingeckoClient(api_key="test_key") as client:
        fetched = await client.get_pool(address)

    assert route.called
    assert fetched.attributes.name == "SOL / USDC"
    assert fetched.attributes.base_token_price_usd == "150.00"
    assert fetched.attributes.reserve_in_usd == "10000000.0"
