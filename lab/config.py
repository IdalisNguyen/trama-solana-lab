"""Configuration management using pydantic-settings."""

from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Coingecko API
    coingecko_api_key: str = Field(
        default="",
        description="Coingecko Pro API key (Analyst plan required)",
    )
    coingecko_base_url: str = Field(
        default="https://pro-api.coingecko.com/api/v3",
        description="Coingecko API base URL",
    )
    coingecko_rate_limit_rpm: int = Field(
        default=500,
        description="Coingecko rate limit (requests per minute)",
    )

    # Database
    database_url: str = Field(
        default="postgresql://lab:lab@localhost:5437/trama_lab",
        description="PostgreSQL connection string",
    )

    # Telegram notifications (optional)
    telegram_bot_token: str | None = Field(
        default=None,
        description="Telegram bot token for notifications",
    )
    telegram_chat_id: str | None = Field(
        default=None,
        description="Telegram chat ID for notifications",
    )

    # Trading defaults
    default_position_size_usdc: float = Field(
        default=1000.0,
        description="Default position size in USDC for backtests",
    )
    default_slippage_bps: int = Field(
        default=30,
        description="Default slippage in basis points",
    )

    # Universe filters
    universe_min_liquidity_usd: float = Field(
        default=100_000.0,
        description="Minimum pool liquidity in USD",
    )
    universe_max_liquidity_usd: float = Field(
        default=500_000_000.0,
        description="Maximum pool liquidity in USD (filters bogus reserves)",
    )
    universe_min_volume_24h_usd: float = Field(
        default=50_000.0,
        description="Minimum 24h volume in USD",
    )
    universe_top_n_pools: int = Field(
        default=30,
        description="Number of top pools to include in universe",
    )

    # Strategy defaults
    trama_length: int = Field(
        default=99,
        description="TRAMA indicator length",
    )
    pivot_lookback: int = Field(
        default=15,
        description="Pivot high/low lookback period (left and right)",
    )
    stop_loss_pct: float = Field(
        default=0.003,
        description="Stop loss percentage below resistance (0.3%)",
    )

    @field_validator("coingecko_api_key")
    @classmethod
    def validate_api_key(cls, v: str) -> str:
        if not v:
            import warnings
            warnings.warn(
                "COINGECKO_API_KEY not set. Live API calls will fail.",
                UserWarning,
                stacklevel=2,
            )
        return v


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
