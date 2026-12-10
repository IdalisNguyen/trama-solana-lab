"""Fetch command - download OHLCV data for pools."""

import asyncio
from datetime import datetime, timedelta

import typer
from rich.console import Console

from lab.coingecko import CoingeckoClient
from lab.config import get_settings
from lab.db import Candle, Pool, get_session, init_db

console = Console()
app = typer.Typer(help="Fetch OHLCV data")


async def _fetch_ohlcv(
    pool_address: str | None,
    all_pools: bool,
    days: int,
    timeframes: list[str],
) -> None:
    """Fetch OHLCV data for pools."""
    settings = get_settings()

    if not settings.coingecko_api_key:
        console.print("[red]Error: COINGECKO_API_KEY not set[/red]")
        raise typer.Exit(1)

    init_db()

    pools_to_fetch: list[Pool] = []

    with get_session() as session:
        if pool_address:
            pool = session.query(Pool).filter(Pool.address == pool_address).first()
            if not pool:
                console.print(f"[red]Pool {pool_address} not found in database[/red]")
                raise typer.Exit(1)
            pools_to_fetch = [pool]
        elif all_pools:
            pools_to_fetch = session.query(Pool).all()
        else:
            console.print("[yellow]Specify --pool or --all[/yellow]")
            raise typer.Exit(1)

        pool_data = [(p.id, p.address, p.name) for p in pools_to_fetch]

    if not pool_data:
        console.print("[yellow]No pools to fetch. Run 'universe fetch --save' first.[/yellow]")
        return

    min_timestamp = int((datetime.utcnow() - timedelta(days=days)).timestamp())

    console.print(f"[blue]Fetching {', '.join(timeframes)} candles for {len(pool_data)} pool(s)...[/blue]")

    async with CoingeckoClient() as client:
        for pool_id, address, name in pool_data:
            console.print(f"\n[cyan]Pool: {name}[/cyan]")

            for tf in timeframes:
                try:
                    if tf == "15m":
                        ohlcv = await client.fetch_full_15m_history(
                            pool_address=address,
                            max_candles=days * 96,
                            min_timestamp=min_timestamp,
                        )
                    elif tf == "1h":
                        ohlcv = await client.fetch_full_ohlcv_history(
                            pool_address=address,
                            timeframe="hour",
                            aggregate=1,
                            max_candles=days * 24,
                            min_timestamp=min_timestamp,
                        )
                    elif tf == "4h":
                        ohlcv = await client.fetch_full_ohlcv_history(
                            pool_address=address,
                            timeframe="hour",
                            aggregate=4,
                            max_candles=days * 6,
                            min_timestamp=min_timestamp,
                        )
                    elif tf == "1d":
                        ohlcv = await client.fetch_full_daily_history(
                            pool_address=address,
                            max_candles=days,
                            min_timestamp=min_timestamp,
                        )
                    else:
                        console.print(f"  [yellow]Unknown timeframe: {tf}[/yellow]")
                        continue

                    with get_session() as session:
                        for dp in ohlcv.data:
                            existing = session.query(Candle).filter(
                                Candle.pool_id == pool_id,
                                Candle.timestamp == dp.datetime,
                                Candle.timeframe == tf,
                            ).first()

                            if existing:
                                existing.open = dp.open
                                existing.high = dp.high
                                existing.low = dp.low
                                existing.close = dp.close
                                existing.volume = dp.volume
                            else:
                                candle = Candle(
                                    pool_id=pool_id,
                                    timestamp=dp.datetime,
                                    timeframe=tf,
                                    open=dp.open,
                                    high=dp.high,
                                    low=dp.low,
                                    close=dp.close,
                                    volume=dp.volume,
                                )
                                session.add(candle)

                    console.print(f"  {tf}: [green]{len(ohlcv.data)} candles[/green]")

                except Exception as e:
                    console.print(f"  {tf}: [red]Error: {e}[/red]")


@app.command("ohlcv")
def fetch_ohlcv(
    pool: str | None = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Fetch all pools"),
    days: int = typer.Option(180, "--days", "-d", help="Days of history"),
    tf: str = typer.Option("all", "--tf", "-t", help="Timeframes: 15m,1h,4h,1d or 'all'"),
) -> None:
    """Fetch OHLCV data from Coingecko."""
    if tf == "all":
        timeframes = ["15m", "1h", "4h", "1d"]
    else:
        timeframes = [t.strip() for t in tf.split(",")]

    asyncio.run(_fetch_ohlcv(pool, all_pools, days, timeframes))


@app.command("status")
def status() -> None:
    """Show data status for pools."""
    init_db()

    with get_session() as session:
        pools = session.query(Pool).all()

        if not pools:
            console.print("[yellow]No pools in database[/yellow]")
            return

        from rich.table import Table
        table = Table(title="OHLCV Data Status")
        table.add_column("Pool", style="cyan")
        table.add_column("15m", justify="right")
        table.add_column("1h", justify="right")
        table.add_column("4h", justify="right")
        table.add_column("1d", justify="right")
        table.add_column("First", justify="right")
        table.add_column("Last", justify="right")

        for pool in pools:
            counts = {}
            for tf in ["15m", "1h", "4h", "1d"]:
                counts[tf] = session.query(Candle).filter(
                    Candle.pool_id == pool.id,
                    Candle.timeframe == tf
                ).count()

            first = session.query(Candle).filter(
                Candle.pool_id == pool.id
            ).order_by(Candle.timestamp.asc()).first()

            last = session.query(Candle).filter(
                Candle.pool_id == pool.id
            ).order_by(Candle.timestamp.desc()).first()

            table.add_row(
                pool.name[:25],
                str(counts["15m"]),
                str(counts["1h"]),
                str(counts["4h"]),
                str(counts["1d"]),
                first.timestamp.strftime("%Y-%m-%d") if first else "N/A",
                last.timestamp.strftime("%Y-%m-%d") if last else "N/A",
            )

        console.print(table)
