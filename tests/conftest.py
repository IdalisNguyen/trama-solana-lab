"""Pytest fixtures and configuration."""

import pytest
import pandas as pd
import numpy as np
from datetime import datetime, timedelta


@pytest.fixture
def sample_ohlcv_df() -> pd.DataFrame:
    """Generate sample OHLCV data for testing."""
    np.random.seed(42)
    n_bars = 200
    
    base_price = 100.0
    returns = np.random.randn(n_bars) * 0.02
    
    close = base_price * np.exp(np.cumsum(returns))
    
    high = close * (1 + np.abs(np.random.randn(n_bars) * 0.01))
    low = close * (1 - np.abs(np.random.randn(n_bars) * 0.01))
    open_price = low + (high - low) * np.random.rand(n_bars)
    
    volume = np.random.rand(n_bars) * 1000000 + 100000
    
    start_time = datetime(2026, 6, 1, 0, 0, 0)
    timestamps = [start_time + timedelta(hours=4 * i) for i in range(n_bars)]
    
    return pd.DataFrame({
        "timestamp": timestamps,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })


@pytest.fixture
def trending_ohlcv_df() -> pd.DataFrame:
    """Generate trending OHLCV data (uptrend then downtrend)."""
    n_bars = 200
    
    uptrend = np.linspace(100, 150, 100)
    downtrend = np.linspace(150, 120, 100)
    close = np.concatenate([uptrend, downtrend])
    
    noise = np.random.randn(n_bars) * 0.5
    close = close + noise
    
    high = close * 1.005
    low = close * 0.995
    open_price = (high + low) / 2
    
    volume = np.ones(n_bars) * 500000
    
    start_time = datetime(2026, 6, 1, 0, 0, 0)
    timestamps = [start_time + timedelta(hours=4 * i) for i in range(n_bars)]
    
    return pd.DataFrame({
        "timestamp": timestamps,
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    })


@pytest.fixture
def mock_megafilter_response() -> dict:
    """Mock Coingecko megafilter API response."""
    return {
        "data": [
            {
                "id": "solana_pool1",
                "type": "pool",
                "attributes": {
                    "name": "SOL / USDC",
                    "address": "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
                    "base_token_price_usd": "150.00",
                    "reserve_in_usd": "10000000.0",
                    "pool_fee": "0.003",
                    "volume_usd": {
                        "h24": "5000000.0",
                        "h6": "1000000.0",
                        "h1": "200000.0",
                    },
                },
                "relationships": {
                    "base_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112"}},
                    "quote_token": {"data": {"id": "solana_EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"}},
                    "dex": {"data": {"id": "raydium"}},
                },
            },
            {
                "id": "solana_pool2",
                "type": "pool",
                "attributes": {
                    "name": "BONK / SOL",
                    "address": "BonkPool123456789012345678901234567890123",
                    "base_token_price_usd": "0.00001",
                    "reserve_in_usd": "5000000.0",
                    "pool_fee": "0.003",
                    "volume_usd": {
                        "h24": "2000000.0",
                    },
                },
                "relationships": {
                    "base_token": {"data": {"id": "solana_DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"}},
                    "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112"}},
                    "dex": {"data": {"id": "orca"}},
                },
            },
        ],
        "included": [
            {
                "id": "solana_So11111111111111111111111111111111111111112",
                "type": "token",
                "attributes": {"symbol": "SOL", "name": "Wrapped SOL"},
            },
            {
                "id": "solana_EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                "type": "token",
                "attributes": {"symbol": "USDC", "name": "USD Coin"},
            },
        ],
    }


@pytest.fixture
def mock_ohlcv_response() -> dict:
    """Mock Coingecko OHLCV API response."""
    base_time = int(datetime(2026, 12, 1, 0, 0, 0).timestamp())
    
    ohlcv_list = []
    price = 100.0
    
    for i in range(100):
        ts = base_time + (i * 4 * 3600)
        change = np.random.randn() * 2
        o = price
        c = price + change
        h = max(o, c) + abs(np.random.randn())
        l = min(o, c) - abs(np.random.randn())
        v = 100000 + np.random.rand() * 50000
        
        ohlcv_list.append([ts, o, h, l, c, v])
        price = c
    
    return {
        "data": {
            "id": "test_pool",
            "type": "ohlcv",
            "attributes": {
                "ohlcv_list": ohlcv_list,
            },
        },
    }


@pytest.fixture
def mock_jupiter_quote_response() -> dict:
    """Mock Jupiter quote API response."""
    return {
        "inputMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "outputMint": "So11111111111111111111111111111111111111112",
        "inAmount": "1000000000",
        "outAmount": "6666666",
        "priceImpactPct": "0.01",
        "otherAmountThreshold": "6600000",
        "swapMode": "ExactIn",
        "routePlan": [
            {
                "swapInfo": {
                    "ammKey": "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
                    "label": "Raydium",
                    "inputMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                    "outputMint": "So11111111111111111111111111111111111111112",
                    "inAmount": "1000000000",
                    "outAmount": "6666666",
                    "feeAmount": "3000000",
                    "feeMint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
                },
                "percent": 100,
            },
        ],
    }
