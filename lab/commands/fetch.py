"""Fetch command - download OHLCV data for pools."""

import asyncio
from datetime import datetime, timedelta
from typing import Optional

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn

from lab.config import get_settings
from lab.coingecko import CoingeckoClient
from lab.db import get_session, init_db, Pool, Candle

console = Console()
app = typer.Typer(help="Fetch OHLCV data")


async def _fetch_ohlcv(
    pool_address: Optional[str],
    all_pools: bool,
    days: int,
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
    
    console.print(f"[blue]Fetching {days} days of 4h candles for {len(pool_data)} pool(s)...[/blue]")
    
    async with CoingeckoClient() as client:
        for pool_id, address, name in pool_data:
            console.print(f"  Fetching: {name[:40]}...")
            
            try:
                ohlcv = await client.fetch_full_ohlcv_history(
                    pool_address=address,
                    aggregate=4,
                    max_candles=days * 6,
                    min_timestamp=min_timestamp,
                )
                
                with get_session() as session:
                    for dp in ohlcv.data:
                        existing = session.query(Candle).filter(
                            Candle.pool_id == pool_id,
                            Candle.timestamp == dp.datetime,
                            Candle.timeframe == "4h",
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
                                timeframe="4h",
                                open=dp.open,
                                high=dp.high,
                                low=dp.low,
                                close=dp.close,
                                volume=dp.volume,
                            )
                            session.add(candle)
                
                console.print(f"    [green]Saved {len(ohlcv.data)} candles[/green]")
                
            except Exception as e:
                console.print(f"    [red]Error: {e}[/red]")


@app.command("ohlcv")
def fetch_ohlcv(
    pool: Optional[str] = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Fetch all pools"),
    days: int = typer.Option(180, "--days", "-d", help="Days of history"),
) -> None:
    """Fetch 4h OHLCV data from Coingecko."""
    asyncio.run(_fetch_ohlcv(pool, all_pools, days))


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
        table.add_column("Candles", justify="right")
        table.add_column("First", justify="right")
        table.add_column("Last", justify="right")
        
        for pool in pools:
            candle_count = session.query(Candle).filter(Candle.pool_id == pool.id).count()
            
            if candle_count > 0:
                first = session.query(Candle).filter(
                    Candle.pool_id == pool.id
                ).order_by(Candle.timestamp.asc()).first()
                
                last = session.query(Candle).filter(
                    Candle.pool_id == pool.id
                ).order_by(Candle.timestamp.desc()).first()
                
                table.add_row(
                    pool.name[:30],
                    str(candle_count),
                    first.timestamp.strftime("%Y-%m-%d") if first else "N/A",
                    last.timestamp.strftime("%Y-%m-%d") if last else "N/A",
                )
            else:
                table.add_row(pool.name[:30], "0", "N/A", "N/A")
        
        console.print(table)
