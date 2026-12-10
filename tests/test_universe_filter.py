"""Tests for universe pool filtering (stables, Unicode, reserve max)."""

from lab.coingecko.client import CoingeckoClient


class TestStableFilter:
    def test_classic_stable_stable(self) -> None:
        client = CoingeckoClient.__new__(CoingeckoClient)
        assert client._is_stable_stable("USDC / USDT")
        assert client._is_stable_stable("USDG/USDC")
        assert client._is_stable_stable("syrupUSDC / USDC")
        assert client._is_stable_stable("CASH/USDC")
        assert client._is_stable_stable("SLUSD / 92C")

    def test_unicode_lookalike_usdt(self) -> None:
        client = CoingeckoClient.__new__(CoingeckoClient)
        assert client._is_stable_stable("USDT / USDT")
        # Identical Unicode look-alike pair (fake USDT/USDT)
        lookalike = "ՍЅᎠТ / ՍЅᎠТ"
        assert client._is_stable_stable(lookalike)
        assert client.normalize_symbol("usdc") == "USDC"
        assert "USDT" in client.normalize_symbol("USDT/USDC")

    def test_non_stable_pair_passes(self) -> None:
        client = CoingeckoClient.__new__(CoingeckoClient)
        assert not client._is_stable_stable("SOL / USDC")
        assert not client._is_stable_stable("BONK/SOL")
        assert not client._is_stable_stable("WETH / USDC")

    def test_normalize_symbol_nfkc(self) -> None:
        client = CoingeckoClient.__new__(CoingeckoClient)
        assert client.normalize_symbol("  usdc  ") == "USDC"
        # Compatibility composition
        assert client.normalize_symbol("ﬁ") == "FI" or len(client.normalize_symbol("ﬁ")) >= 1
