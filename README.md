# TRAMA Solana Lab

Backtest & signal lab for Solana DEX pools using Coingecko onchain data and Jupiter quotes.

**Entry for Coingecko x Superteam "Long Tail" Solana Hackathon**  
Trading & Financial Markets Track | Build window: 2026-12-01 to 2026-12-15

> **Data powered by Coingecko API / On-chain data provided by GeckoTerminal**

⚠️ **PAPER TRADING ONLY** – This software generates signals and backtests for research purposes. It does not place or execute any real trades. Short positions are simulated only (spot DEX cannot short).

## Features

- **Universe Selection**: Filter liquid Solana pools via Coingecko megafilter API
- **Multi-Timeframe Data**: Fetch 15m, 1h, 4h, and 1d candles with pagination
- **Dip Desk Strategies**: Long (R1) and Short (R2) strategies based on the author's trading rules
- **Technical Indicators**: TRAMA, VWAP, ATR, EMA, pivot detection, FVG/IFVG zones
- **Backtest Engine**: Long/short paper trading with per-side stats, fees, and slippage modeling
- **Jupiter Quote Check**: Validate execution feasibility via Jupiter quote API (no transactions)
- **PostgreSQL Storage**: Persistent storage for pools, candles, signals, and backtest results
- **Dashboard**: Local chart for the cbBTC, WETH, and SOL pools with Dip Desk levels

## Quick Start

### Prerequisites

- Python 3.11+
- Docker (for PostgreSQL)
- Coingecko Pro API key (Analyst plan for onchain endpoints)

### Setup

```bash
# Clone and enter directory
git clone https://github.com/IdalisNguyen/trama-solana-lab.git
cd trama-solana-lab

# Create virtual environment
python -m venv venv
source venv/bin/activate  # or `venv\Scripts\activate` on Windows

# Install dependencies
pip install -e ".[dev]"

# Copy environment template
cp .env.example .env
# Edit .env with your COINGECKO_API_KEY

# Start PostgreSQL (use `docker-compose up -d` on the older Compose v1 client)
docker compose up -d

# Initialize database
python -m lab init
```

### Basic Usage

```bash
# Load the pinned pools in universe/pools.txt.
# The daily Coingecko top-30 changes, so this list is the published universe.
python -m lab universe load

# Candles for those pools, 2026-05-01 through 2026-12-10 UTC.
python -m lab fetch ohlcv --pinned --from 2026-05-01 --to 2026-12-10 --tf all

# Dip Desk Long. Defaults are --fee 30 --slippage 30
# (30 bps fee + 30 bps slippage each side). --pinned uses the same dates.
# Leave off --save until you want the run stored.
python -m lab backtest run --pinned --from 2026-05-01 --to 2026-12-10 --strategy dip_long

# Same window, paper shorts. Spot DEX cannot short, so this never sends an order.
python -m lab backtest run --pinned --from 2026-05-01 --to 2026-12-10 --strategy dip_short

# Optional: today's liquid pools, which will not match the published numbers.
python -m lab universe fetch --top 30 --save

# Or with the EMA crossover example
python -m lab backtest run --pinned --strategy ema_cross

# Generate signals with Dip Desk Long strategy
python -m lab signals generate --all --strategy dip_long

# Check Jupiter quote for a token (pass --decimals for non-SOL tokens)
python -m lab quote check <TOKEN_MINT> <CANDLE_PRICE> --amount 1000 --decimals 8
```

`dip_short` is paper-only. Both backtests print one row per pinned pool and a totals line. The published totals are in [Results](#results--limitations).

### Dashboard

The chart reads Solana pool candles from Coingecko and draws the open Dip Desk trade. It does not place orders. Shorts stay paper-only. PostgreSQL has to be running before the server starts: startup creates the `dashboard_signals` table, and dismiss / close rows are stored there. Candle history is still fetched from Coingecko, not from the local candle tables.

```bash
source venv/bin/activate
python serve_dashboard.py
```

Open http://127.0.0.1:8765

The server listens on localhost only. It serves the chart and the `/api/klines`, `/api/tickers`, `/api/signal`, and `/api/signals` routes. It does not serve the rest of the repository. `COINGECKO_API_KEY` in `.env` is required. The chart shows three pools: cbBTC/USDC, WETH/SOL (USD price), and the deepest SOL/USDC pool. A long shows entry, stop, and the 2R target. A short shows entry, the current trailing stop, and the +1R breakeven milestone. The FVG that the signal tested is drawn as a band across the chart. Hover a level to read it. Dismiss hides that drawing, and the saved list can show it again. Close ends that paper trade so the next scan can look for a new entry; the same FVG stays blocked for 14 days. Those rows are stored in the `dashboard_signals` table of the lab database. The `signals` table is still the backtest history.

## CLI Commands

| Command | Description |
|---------|-------------|
| `lab init` | Initialize the database |
| `lab universe load` | Load the pinned pools in `universe/pools.txt` |
| `lab universe fetch` | Fetch today's pools from Coingecko megafilter |
| `lab universe list` | List pools in local database |
| `lab fetch ohlcv` | Fetch OHLCV data for pools |
| `lab fetch status` | Show data status per pool |
| `lab backtest run` | Run backtest on pools |
| `lab backtest history` | Show backtest run history |
| `lab signals generate` | Generate trading signals |
| `lab signals list` | List recent signals |
| `lab quote get` | Get Jupiter swap quote |
| `lab quote check` | Compare candle price with Jupiter quote |

## Strategy Rules

### Dip Desk Long (R1)

Based on the author's own trading rules, re-implemented from scratch.

**Entry Conditions (all must be true):**
1. **Dip Band**: Price is 3-5% below the 7-day high (168 1h bars)
2. **15m Trigger**: VWAP reclaim OR higher low pattern on 15m
3. **Zone**: Valid FVG/IFVG zone touch (not pure IFVG). That first touch is the signal and the trade enters on the close of that 15m candle (`entry_mode = "immediate"`, the default). An optional `"retest"` mode waits for a later 15m close that retests the same FVG after price has closed back outside it. It can also expire after N bars and re-check the dip/rally conditions on the entry bar. On the pinned pools in `universe/pools.txt`, over 2026-05-01 to 2026-12-10, the retest mode did not improve results.
4. **No Falling Knife**: 24h price change >= -2%

**Exit Rules:**
- **Stop Loss**: Further of (zone_lo × 0.999) or (entry - 2×ATR14)
- **Take Profit**: 2R (twice the risk)
- **Max Hold**: 5 days

### Dip Desk Short (R2)

**⚠️ PAPER-ONLY**: Spot DEX cannot short. Signals are for research/perps.

**Entry Conditions (all must be true):**
1. **Rally**: Price is >= 3% above the 7-day low
2. **15m Trigger**: VWAP loss OR lower high pattern on 15m
3. **Zone**: Valid FVG/IFVG zone touch (not pure IFVG). That first touch is the signal and the trade enters on the close of that 15m candle (`entry_mode = "immediate"`, the default). An optional `"retest"` mode waits for a later 15m close that retests the same FVG after price has closed back outside it. It can also expire after N bars and re-check the dip/rally conditions on the entry bar. On the pinned pools in `universe/pools.txt`, over 2026-05-01 to 2026-12-10, the retest mode did not improve results.
4. **4h Trend**: Price < EMA50 on 4h
5. **Daily Trend**: Price < EMA20 on 1d (or EMA unavailable)

**Exit Rules:**
- **Initial Stop**: Further of (zone_hi × 1.001) or (entry + 2×ATR14)
- **Trailing Stop**: After +1R profit, stop trails 1R behind the best low
- **Max Hold**: 5 days

### Configurable Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `dip_band_min_pct` | 3.0 | Minimum % below 7-day high |
| `dip_band_max_pct` | 5.0 | Maximum % below 7-day high |
| `rally_min_pct` | 3.0 | Minimum % above 7-day low |
| `knife_filter_pct` | -2.0 | 24h move threshold |
| `atr_stop_multiplier` | 2.0 | ATR multiplier for stops |
| `target_r_multiple` | 2.0 | Take profit R-multiple |
| `trail_at_r` | 1.0 | R profit to start trailing |
| `trail_gap_r` | 1.0 | Trailing gap in R |
| `max_hold_days` | 5 | Maximum position hold time |
| `cooldown_hours` | 6 | Hours between signals per pool |
| `zone_reuse_days` | 14 | Days before zone can signal again |
| `long_entry_mode` / `short_entry_mode` | `immediate` | `immediate` = enter on signal bar; `retest` = wait for FVG retest |
| `long_retest_expiry_bars` / `short_retest_expiry_bars` | 0 | Retest only; drop pending after N 15m bars (0 = never) |
| `long_recheck_on_entry` / `short_recheck_on_entry` | `false` | Retest only; re-check R1 (+ knife / EMAs) on entry bar |

## How Coingecko API is Used

This project uses the Coingecko Pro API (Analyst plan required) for:

1. **Pool Discovery** (`GET /onchain/pools/megafilter`)
   - Filter Solana pools by liquidity, volume, and other criteria
   - Retrieve pool metadata including DEX, tokens, fees

2. **OHLCV Data** (`GET /onchain/networks/solana/pools/{address}/ohlcv/{timeframe}`)
   - 15-minute candles: `minute?aggregate=15` (1000 bars per page, paginated)
   - 1-hour candles: `hour?aggregate=1`
   - 4-hour candles: `hour?aggregate=4`
   - Daily candles: `day` (UTC aligned)
   - All timeframes paginate backwards using `before_timestamp` for full history

**Rate Limiting**: The client implements automatic rate limiting (default 500 req/min) with exponential backoff on errors.

The free Analyst key used for this demo expires on 2026-12-31, after the track publishes results on 2026-12-22, so a public demo still has data through judging.

## How Solana is Used

1. **Pool Data**: All OHLCV data comes from Solana DEX pools (Raydium, Orca, etc.) via Coingecko's onchain API

2. **Jupiter Quotes**: The quote module calls Jupiter's API to:
   - Validate that a signal's entry price is achievable
   - Estimate real slippage and price impact for a given size
   - **No transactions are signed or sent**

3. **Token Addresses**: Pool base/quote tokens are Solana SPL token addresses

## Design Decisions for DEX Port

The strategies were originally designed for CEX (BTC/ETH on BingX). These adaptations were made for Solana DEX pools:

| Decision | Implementation |
|----------|----------------|
| **Multi-timeframe** | Ingest 15m, 1h, 4h, 1d per pool |
| **Daily candles** | UTC-aligned (not exchange's 16:00 UTC) |
| **Signal evaluation** | On closed 15m candles; entry = that close |
| **VWAP volume** | Uses USD volume from Coingecko |
| **Gap handling** | Gaps are preserved; strategy skips missing bars |
| **Costs** | Each side pays `--fee` plus `--slippage` (CLI default 30 bps + 30 bps). A thin extra slippage is added when the trade is large versus pool liquidity |
| **Short positions** | Paper-only (labeled in output) |
| **Zone dedup** | Relative precision (not 4 decimals) for tiny-price tokens |
| **SMT label** | Dropped (requires BTC+ETH correlation) |

### Ambiguity Resolutions

1. **Entry instant**: Signals fire on closed 15m candles (deterministic)
2. **Expiry fill**: Uses close of last 15m bar before entry + 5 days
3. **Conflict rule**: Applied per pool (not cross-pool)
4. **D1 filter when unavailable**: Short passes, mirroring original behavior
5. **Doji candles**: Neither bullish nor bearish, so zone condition fails

### Effective Backtest Window

The published run is `universe/pools.txt` from 2026-05-01 through 2026-12-10 UTC. `--pinned` applies that window. A pool whose Coingecko history starts later uses its first bar inside the window. Bars after 2026-12-10 are ignored, so a fetch on a later day still covers the same dates.

## Results / Limitations

These numbers are an `immediate` run of the commands in Quick Start: `universe load`, then `fetch ohlcv --pinned --from 2026-05-01 --to 2026-12-10`, then `backtest run --pinned` on those dates. All 21 pinned pools have enough bars. Capital is $1,000 per pool. Gross PnL ignores trading costs. Net PnL includes them. Profit factor is winning dollars divided by losing dollars on that net PnL.

Long has no edge. Short is about break-even after a 10 bps per side cost, once one pool whose paper size cannot be filled is set aside.

The CLI default is `--fee 30 --slippage 30`: 30 bps of fee plus 30 bps of base slippage on the entry, and the same again on the exit. That is 60 bps per side before the liquidity add-on, about 120 bps round trip. Base slippage also grows by `0.5 * trade size / pool liquidity`. The cheaper run below is `--fee 10 --slippage 0`.

At the default cost the commands finish with:

```text
dip_long:  Totals: 574 trades, Gross PnL: $-776, Net PnL: $-6,422
dip_short: Totals: 888 trades, Gross PnL: $+43,743, Net PnL: $+16,270
```

SKHY/USDC is 29 of those short trades: gross +$41,215, net +$22,940 at the default cost, and net +$28,868 at 10 bps per side. The size compounds from $1,000 into a position that pool cannot take. Its first stored bar is 2026-09-01. Every other pinned pool loses on the short after the default cost (median about −$305).

### Default 60 bps per side

| Set | Side | Trades | Gross | Net | Profit factor |
|-----|------|--------|-------|-----|---------------|
| 21 pinned pools | Long | 574 | −$776 | −$6,422 | 0.42 |
| 21 pinned pools | Short | 888 | +$43,743 | +$16,270 | 1.54 |
| 20 pools, SKHY removed | Long | 559 | −$478 | −$6,004 | 0.44 |
| 20 pools, SKHY removed | Short | 859 | +$2,528 | −$6,670 | 0.52 |

### 10 bps per side (`--fee 10 --slippage 0`)

| Set | Side | Trades | Gross | Net | Profit factor |
|-----|------|--------|-------|-----|---------------|
| 21 pinned pools | Long | 574 | −$776 | −$2,389 | 0.75 |
| 20 pools, SKHY removed | Long | 559 | −$478 | −$2,066 | 0.77 |
| 21 pinned pools | Short | 888 | +$43,743 | +$28,490 | 1.97 |
| 20 pools, SKHY removed | Short | 859 | +$2,528 | −$378 | 0.97 |

The 20-pool short net of −$378, profit factor 0.97, is the break-even result. The 21-pool short profit factor above 1 is the SKHY fills.

### Dashboard pools (cbBTC/USDC, WETH/SOL, SOL/USDC)

These three are in the pinned list and on the chart. Same window and rules.

Default 60 bps per side:

| Side | Trades | Gross | Net | Profit factor |
|------|--------|-------|-----|---------------|
| Long | 74 | −$80 | −$844 | 0.40 |
| Short | 117 | +$885 | −$586 | 0.70 |

10 bps per side:

| Side | Trades | Gross | Net | Profit factor |
|------|--------|-------|-----|---------------|
| Long | 74 | −$80 | −$236 | 0.79 |
| Short | 117 | +$885 | +$557 | 1.31 |

Retest entry did not beat immediate entry on this history, so the default stays `immediate`. The sample is small and the pools move together. The track does not require a profitable backtest.

## Project Structure

```
trama-solana-lab/
├── lab/
│   ├── __main__.py      # CLI entry point
│   ├── config.py        # pydantic-settings configuration
│   ├── backtest/        # Backtest engine
│   ├── coingecko/       # Coingecko API client
│   ├── commands/        # CLI commands
│   ├── db/              # SQLAlchemy models
│   ├── indicators/      # Technical indicators
│   ├── jupiter/         # Jupiter quote client
│   ├── strategy/        # Trading strategies
│   ├── api/             # FastAPI dashboard (TODO)
│   └── notify/          # Telegram notifier (TODO)
├── tests/               # pytest tests
├── serve_dashboard.py   # Local chart server (127.0.0.1:8765)
├── dashboard.html       # Chart page
├── universe/pools.txt   # Pinned pool addresses for the published backtest
├── docker-compose.yml   # PostgreSQL setup
├── pyproject.toml       # Package configuration
└── .env.example         # Environment template
```

## Running Tests

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=lab

# Run specific test file
pytest tests/test_indicators.py -v

# Dashboard server plus the shared short-trail rule
pytest tests/test_dashboard.py tests/test_short_trail.py -v
```

Tests use mocked HTTP responses and do not require API keys.

## TODO

- [ ] FastAPI service in front of the lab commands
- [ ] Telegram notifications
- [ ] WebSocket for real-time updates
- [ ] Per-pool parameter optimization
- [ ] Monte Carlo simulation
- [ ] Multi-pool correlation analysis

## License

MIT

## Acknowledgments

- [Coingecko](https://www.coingecko.com/) for onchain DEX data
- [GeckoTerminal](https://www.geckoterminal.com/) for pool analytics
- [Jupiter](https://jup.ag/) for swap routing and quotes
- Strategy rules based on the author's own trading methodology
