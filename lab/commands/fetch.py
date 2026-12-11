"""Fetch command - download OHLCV data for pools."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import typer
from rich.console import Console

from lab.coingecko import CoingeckoClient
from lab.config import get_settings
from lab.db import Candle, Pool, get_session, init_db
from lab.pinned import (
    DEFAULT_FROM,
    DEFAULT_TO,
    parse_iso_date,
    read_pinned_addresses,
    window_bounds,
)

console = Console()
app = typer.Typer(help="Fetch OHLCV data")


async def _fetch_ohlcv(
    pool_address: str | None,
    all_pools: bool,
    pinned: bool,
    days: int,
    timeframes: list[str],
    from_date: date | None,
    to_date: date | None,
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
        elif pinned or all_pools:
            query = session.query(Pool)
            if pinned:
                addresses = read_pinned_addresses()
                query = query.filter(Pool.address.in_(addresses))
                found = {p.address for p in query.all()}
                missing = [address for address in addresses if address not in found]
                for address in missing:
                    console.print(f"[yellow]Skipping {address}: not loaded. Run 'universe load'.[/yellow]")
                pools_to_fetch = [p for p in session.query(Pool).all() if p.address in found]
                order = {address: index for index, address in enumerate(addresses)}
                pools_to_fetch.sort(key=lambda pool: order.get(pool.address, 0))
            else:
                pools_to_fetch = query.all()
        else:
            console.print("[yellow]Specify --pool, --pinned, or --all[/yellow]")
            raise typer.Exit(1)

        pool_data = [(p.id, p.address, p.name) for p in pools_to_fetch]

    if not pool_data:
        console.print("[yellow]No pools to fetch. Run 'universe load' first.[/yellow]")
        return

    if from_date is not None or to_date is not None or pinned:
        start = from_date or DEFAULT_FROM
        end = to_date or DEFAULT_TO
        start_at, end_at = window_bounds(start, end)
        min_timestamp = int(start_at.replace(tzinfo=timezone.utc).timestamp())
        until_timestamp = int(end_at.replace(tzinfo=timezone.utc).timestamp())
        span_days = (end - start).days + 1
        drop_last = False
        console.print(f"[blue]Candle window {start.isoformat()} to {end.isoformat()} UTC[/blue]")
    else:
        start_at = end_at = None
        min_timestamp = int((datetime.utcnow() - timedelta(days=days)).timestamp())
        until_timestamp = None
        span_days = days
        drop_last = True

    console.print(f"[blue]Fetching {', '.join(timeframes)} candles for {len(pool_data)} pool(s)...[/blue]")

    async with CoingeckoClient() as client:
        for pool_id, address, name in pool_data:
            console.print(f"\n[cyan]Pool: {name}[/cyan]")

            for tf in timeframes:
                try:
                    if tf == "15m":
                        ohlcv = await client.fetch_full_15m_history(
                            pool_address=address,
                            max_candles=span_days * 96 + 96,
                            min_timestamp=min_timestamp,
                            until_timestamp=until_timestamp,
                            drop_last_candle=drop_last,
                        )
                    elif tf == "1h":
                        ohlcv = await client.fetch_full_ohlcv_history(
                            pool_address=address,
                            timeframe="hour",
                            aggregate=1,
                            max_candles=span_days * 24 + 24,
                            min_timestamp=min_timestamp,
                            until_timestamp=until_timestamp,
                            drop_last_candle=drop_last,
                        )
                    elif tf == "4h":
                        ohlcv = await client.fetch_full_ohlcv_history(
                            pool_address=address,
                            timeframe="hour",
                            aggregate=4,
                            max_candles=span_days * 6 + 6,
                            min_timestamp=min_timestamp,
                            until_timestamp=until_timestamp,
                            drop_last_candle=drop_last,
                        )
                    elif tf == "1d":
                        ohlcv = await client.fetch_full_daily_history(
                            pool_address=address,
                            max_candles=span_days + 2,
                            min_timestamp=min_timestamp,
                            until_timestamp=until_timestamp,
                            drop_last_candle=drop_last,
                        )
                    else:
                        console.print(f"  [yellow]Unknown timeframe: {tf}[/yellow]")
                        continue

                    with get_session() as session:
                        stored = {
                            row[0]
                            for row in session.query(Candle.timestamp).filter(
                                Candle.pool_id == pool_id,
                                Candle.timeframe == tf,
                            )
                        }
                        added = 0
                        for dp in ohlcv.data:
                            ts = dp.datetime
                            if start_at is not None and (ts < start_at or ts >= end_at):
                                continue
                            if ts in stored:
                                continue
                            session.add(Candle(
                                pool_id=pool_id,
                                timestamp=ts,
                                timeframe=tf,
                                open=dp.open,
                                high=dp.high,
                                low=dp.low,
                                close=dp.close,
                                volume=dp.volume,
                            ))
                            stored.add(ts)
                            added += 1

                    console.print(
                        f"  {tf}: [green]{len(ohlcv.data)} fetched, {added} new[/green]"
                    )

                except Exception as e:
                    console.print(f"  {tf}: [red]Error: {e}[/red]")


@app.command("ohlcv")
def fetch_ohlcv(
    pool: str | None = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Fetch all pools"),
    pinned: bool = typer.Option(False, "--pinned", help="Fetch universe/pools.txt"),
    days: int = typer.Option(180, "--days", "-d", help="Days of history, ignored with --pinned or --from"),
    tf: str = typer.Option("all", "--tf", "-t", help="Timeframes: 15m,1h,4h,1d or 'all'"),
    from_date: str | None = typer.Option(None, "--from", help="First day YYYY-MM-DD UTC"),
    to_date: str | None = typer.Option(None, "--to", help="Last day YYYY-MM-DD UTC"),
) -> None:
    """Fetch OHLCV data from Coingecko."""
    if tf == "all":
        timeframes = ["15m", "1h", "4h", "1d"]
    else:
        timeframes = [t.strip() for t in tf.split(",")]

    asyncio.run(_fetch_ohlcv(
        pool,
        all_pools,
        pinned,
        days,
        timeframes,
        parse_iso_date(from_date) if from_date else None,
        parse_iso_date(to_date) if to_date else None,
    ))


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
