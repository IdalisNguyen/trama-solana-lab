"""Universe command - fetch and filter Solana pools from Coingecko."""

import asyncio

import typer
from rich.console import Console
from rich.table import Table

from lab.coingecko import CoingeckoClient
from lab.config import get_settings
from lab.db import Pool, get_session, init_db

console = Console()
app = typer.Typer(help="Manage the pool universe")


async def _fetch_universe(
    min_liquidity: float | None,
    min_volume: float | None,
    top_n: int,
    save: bool,
    exclude_stable: bool,
) -> None:
    """Fetch pools from Coingecko megafilter."""
    settings = get_settings()

    if not settings.coingecko_api_key:
        console.print("[red]Error: COINGECKO_API_KEY not set[/red]")
        raise typer.Exit(1)

    console.print("[blue]Fetching Solana pools from Coingecko...[/blue]")

    async with CoingeckoClient() as client:
        response = await client.get_megafilter_all_pages(
            networks="solana",
            reserve_usd_min=min_liquidity or settings.universe_min_liquidity_usd,
            reserve_usd_max=settings.universe_max_liquidity_usd,
            h24_volume_usd_min=min_volume or settings.universe_min_volume_24h_usd,
            max_pools=top_n,
            sort="h24_volume_usd_desc",
            exclude_stable_stable=exclude_stable,
        )

    pools_data = response.data

    table = Table(title=f"Top {len(pools_data)} Solana Pools")
    table.add_column("Name", style="cyan")
    table.add_column("Address", style="dim")
    table.add_column("DEX")
    table.add_column("Liquidity (USD)", justify="right")
    table.add_column("24h Volume (USD)", justify="right")

    for pool in pools_data:
        liquidity = pool.attributes.reserve_in_usd or "N/A"
        if liquidity != "N/A":
            liquidity = f"${float(liquidity):,.0f}"

        volume = pool.attributes.volume_usd
        vol_24h = "N/A"
        if volume and volume.get("h24"):
            vol_24h = f"${float(volume['h24']):,.0f}"

        table.add_row(
            pool.attributes.name[:40],
            pool.attributes.address[:12] + "...",
            pool.get_dex_id()[:15],
            liquidity,
            vol_24h,
        )

    console.print(table)

    if save:
        init_db()

        with get_session() as session:
            for pool_data in pools_data:
                volume = pool_data.attributes.volume_usd
                vol_24h = None
                if volume and volume.get("h24"):
                    vol_24h = float(volume["h24"])

                reserve = None
                if pool_data.attributes.reserve_in_usd:
                    reserve = float(pool_data.attributes.reserve_in_usd)

                fee = None
                if pool_data.attributes.pool_fee:
                    fee = float(pool_data.attributes.pool_fee)

                base_token_id = ""
                quote_token_id = ""
                base_symbol = "?"
                quote_symbol = "?"

                if pool_data.relationships:
                    if pool_data.relationships.base_token:
                        bt = pool_data.relationships.base_token.get("data", {})
                        base_token_id = bt.get("id", "").split("_")[-1] if "_" in bt.get("id", "") else ""
                        token_info = response.get_token_info(bt.get("id", ""))
                        if token_info:
                            base_symbol = token_info.attributes.get("symbol", "?")

                    if pool_data.relationships.quote_token:
                        qt = pool_data.relationships.quote_token.get("data", {})
                        quote_token_id = qt.get("id", "").split("_")[-1] if "_" in qt.get("id", "") else ""
                        token_info = response.get_token_info(qt.get("id", ""))
                        if token_info:
                            quote_symbol = token_info.attributes.get("symbol", "?")

                existing = session.query(Pool).filter(Pool.address == pool_data.attributes.address).first()

                if existing:
                    existing.name = pool_data.attributes.name
                    existing.reserve_usd = reserve
                    existing.volume_24h_usd = vol_24h
                    existing.fee_tier = fee
                else:
                    new_pool = Pool(
                        address=pool_data.attributes.address,
                        name=pool_data.attributes.name,
                        dex_id=pool_data.get_dex_id(),
                        base_token_address=base_token_id,
                        base_token_symbol=base_symbol,
                        quote_token_address=quote_token_id,
                        quote_token_symbol=quote_symbol,
                        reserve_usd=reserve,
                        volume_24h_usd=vol_24h,
                        fee_tier=fee,
                    )
                    session.add(new_pool)

        console.print(f"[green]Saved {len(pools_data)} pools to database[/green]")


@app.command("fetch")
def fetch(
    min_liquidity: float | None = typer.Option(None, "--min-liquidity", "-l", help="Min liquidity USD"),
    min_volume: float | None = typer.Option(None, "--min-volume", "-v", help="Min 24h volume USD"),
    top_n: int = typer.Option(30, "--top", "-n", help="Number of top pools"),
    save: bool = typer.Option(False, "--save", "-s", help="Save to database"),
    exclude_stable: bool = typer.Option(True, "--exclude-stable/--include-stable", help="Exclude stable-stable pairs"),
) -> None:
    """Fetch pool universe from Coingecko megafilter."""
    asyncio.run(_fetch_universe(min_liquidity, min_volume, top_n, save, exclude_stable))


@app.command("list")
def list_pools() -> None:
    """List pools in the local database."""
    init_db()

    with get_session() as session:
        pools = session.query(Pool).order_by(Pool.volume_24h_usd.desc()).limit(50).all()

        if not pools:
            console.print("[yellow]No pools in database. Run 'universe fetch --save' first.[/yellow]")
            return

        table = Table(title=f"Stored Pools ({len(pools)})")
        table.add_column("Name", style="cyan")
        table.add_column("Address", style="dim")
        table.add_column("Pair")
        table.add_column("Liquidity", justify="right")
        table.add_column("24h Volume", justify="right")

        for pool in pools:
            liq = f"${pool.reserve_usd:,.0f}" if pool.reserve_usd else "N/A"
            vol = f"${pool.volume_24h_usd:,.0f}" if pool.volume_24h_usd else "N/A"
            pair = f"{pool.base_token_symbol}/{pool.quote_token_symbol}"

            table.add_row(
                pool.name[:35],
                pool.address[:12] + "...",
                pair,
                liq,
                vol,
            )

        console.print(table)
