"""Pydantic schemas for Coingecko API responses."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TokenInfo(BaseModel):
    """Token information from pool data."""

    address: str
    name: str
    symbol: str
    image_url: str | None = None


class PoolAttributes(BaseModel):
    """Pool attributes from megafilter response."""

    name: str
    address: str
    base_token_price_usd: str | None = None
    quote_token_price_usd: str | None = None
    base_token_price_native_currency: str | None = None
    fdv_usd: str | None = None
    market_cap_usd: str | None = None
    reserve_in_usd: str | None = None
    pool_fee: str | None = None

    price_change_percentage: dict[str, str | None] | None = None
    transactions: dict[str, Any] | None = None
    volume_usd: dict[str, str | None] | None = None


class PoolRelationships(BaseModel):
    """Pool relationships from API response."""

    base_token: dict[str, Any] | None = None
    quote_token: dict[str, Any] | None = None
    dex: dict[str, Any] | None = None


class PoolData(BaseModel):
    """Pool data from megafilter or pool endpoint."""

    id: str
    type: str = "pool"
    attributes: PoolAttributes
    relationships: PoolRelationships | None = None

    def get_dex_id(self) -> str:
        """Extract DEX ID from relationships."""
        if self.relationships and self.relationships.dex:
            dex_data = self.relationships.dex.get("data", {})
            return dex_data.get("id", "unknown")
        return "unknown"

    def get_base_token_address(self) -> str:
        """Extract base token address from relationships."""
        if self.relationships and self.relationships.base_token:
            token_data = self.relationships.base_token.get("data", {})
            token_id = token_data.get("id", "")
            if "_" in token_id:
                return token_id.split("_", 1)[1]
        return ""

    def get_quote_token_address(self) -> str:
        """Extract quote token address from relationships."""
        if self.relationships and self.relationships.quote_token:
            token_data = self.relationships.quote_token.get("data", {})
            token_id = token_data.get("id", "")
            if "_" in token_id:
                return token_id.split("_", 1)[1]
        return ""


class PoolResponse(BaseModel):
    """Response from GET /onchain/networks/{network}/pools/{address}."""

    data: PoolData


class IncludedToken(BaseModel):
    """Included token data from API response."""

    id: str
    type: str = "token"
    attributes: dict[str, Any] = Field(default_factory=dict)


class MegafilterResponse(BaseModel):
    """Response from the megafilter endpoint."""

    data: list[PoolData]
    included: list[IncludedToken] | None = None

    def get_token_info(self, token_id: str) -> IncludedToken | None:
        """Get token info from included data."""
        if not self.included:
            return None
        for token in self.included:
            if token.id == token_id:
                return token
        return None


class OHLCVDataPoint(BaseModel):
    """Single OHLCV data point."""

    timestamp: int = Field(alias="dt")
    open: float = Field(alias="o")
    high: float = Field(alias="h")
    low: float = Field(alias="l")
    close: float = Field(alias="c")
    volume: float = Field(alias="v")

    model_config = {"populate_by_name": True}

    @property
    def datetime(self) -> datetime:
        """Convert timestamp to datetime."""
        return datetime.utcfromtimestamp(self.timestamp)


class OHLCVAttributes(BaseModel):
    """OHLCV attributes from API."""

    ohlcv_list: list[list[float]] = Field(default_factory=list)


class OHLCVData(BaseModel):
    """OHLCV data wrapper."""

    id: str
    type: str = "ohlcv"
    attributes: OHLCVAttributes


class OHLCVResponse(BaseModel):
    """Response from the OHLCV endpoint."""

    data: OHLCVData

    def to_datapoints(self) -> list[OHLCVDataPoint]:
        """Convert raw OHLCV list to datapoints."""
        points = []
        for row in self.data.attributes.ohlcv_list:
            if len(row) >= 6:
                points.append(OHLCVDataPoint(
                    dt=int(row[0]),
                    o=row[1],
                    h=row[2],
                    l=row[3],
                    c=row[4],
                    v=row[5],
                ))
        return points


class PoolOHLCV(BaseModel):
    """Processed OHLCV data for a pool."""

    pool_address: str
    timeframe: str
    data: list[OHLCVDataPoint]

    @property
    def earliest_timestamp(self) -> int | None:
        """Get the earliest timestamp in the data."""
        if not self.data:
            return None
        return min(d.timestamp for d in self.data)

    @property
    def latest_timestamp(self) -> int | None:
        """Get the latest timestamp in the data."""
        if not self.data:
            return None
        return max(d.timestamp for d in self.data)
