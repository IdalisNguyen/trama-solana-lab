"""quote get --sell must sell a USDC notional, not that many tokens."""

import pytest

from lab.commands.quote import _get_quote
from lab.jupiter.client import USDC_MINT


class _Quote:
    def __init__(self) -> None:
        self.input_amount = 12_345
        self.output_amount = 1_000_000_000
        self.price_impact_pct = 0.01
        self.route_plan: list = []


class _Client:
    calls: list[dict] = []

    async def __aenter__(self) -> "_Client":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def get_quote(self, **kwargs: object) -> _Quote:
        self.calls.append(kwargs)
        return _Quote()

    async def get_usdc_to_token_quote(self, **kwargs: object) -> _Quote:
        raise AssertionError("buy quote used for a sell")


@pytest.mark.asyncio
async def test_sell_requests_exact_usdc_out(monkeypatch: pytest.MonkeyPatch) -> None:
    _Client.calls = []
    monkeypatch.setattr("lab.commands.quote.JupiterClient", lambda *args, **kwargs: _Client())

    await _get_quote("cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij", 1000.0, False, 8)

    assert _Client.calls == [{
        "input_mint": "cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij",
        "output_mint": USDC_MINT,
        "amount": 1_000_000_000,
        "swap_mode": "ExactOut",
    }]
