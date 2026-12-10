"""Signals command - generate and display trading signals."""

from typing import Optional

import typer
from rich.console import Console
from rich.table import Table
import pandas as pd

from lab.db import get_session, init_db, Pool, Candle, Signal
from lab.strategy import EMACrossStrategy

console = Console()
app = typer.Typer(help="Generate and view signals")


@app.command("generate")
def generate(
    pool: Optional[str] = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Generate for all pools"),
    enable_shorts: bool = typer.Option(False, "--shorts", "-s", help="Enable short signals"),
    save: bool = typer.Option(False, "--save", help="Save signals to database"),
) -> None:
    """Generate signals using example strategy."""
    init_db()
    
    pools_to_check: list[Pool] = []
    
    with get_session() as session:
        if pool:
            p = session.query(Pool).filter(Pool.address == pool).first()
            if not p:
                console.print(f"[red]Pool {pool} not found[/red]")
                raise typer.Exit(1)
            pools_to_check = [p]
        elif all_pools:
            pools_to_check = session.query(Pool).all()
        else:
            console.print("[yellow]Specify --pool or --all[/yellow]")
            raise typer.Exit(1)
        
        pool_data = [(p.id, p.address, p.name) for p in pools_to_check]
    
    strategy = EMACrossStrategy(enable_shorts=enable_shorts)
    
    for pool_id, address, name in pool_data:
        console.print(f"\n[blue]Signals for {name}[/blue]")
        
        with get_session() as session:
            candles = session.query(Candle).filter(
                Candle.pool_id == pool_id,
                Candle.timeframe == "4h",
            ).order_by(Candle.timestamp.asc()).all()
            
            if len(candles) < 50:
                console.print(f"[yellow]Insufficient data ({len(candles)} candles)[/yellow]")
                continue
            
            df = pd.DataFrame([
                {
                    "timestamp": c.timestamp,
                    "open": float(c.open),
                    "high": float(c.high),
                    "low": float(c.low),
                    "close": float(c.close),
                    "volume": float(c.volume),
                }
                for c in candles
            ])
        
        prepared = strategy.prepare(df)
        signals = strategy.generate_signals(prepared)
        
        recent_signals = signals[-20:] if len(signals) > 20 else signals
        
        if not recent_signals:
            console.print("[dim]No signals generated[/dim]")
            continue
        
        table = Table()
        table.add_column("Time")
        table.add_column("Type")
        table.add_column("Price", justify="right")
        table.add_column("Stop Loss", justify="right")
        table.add_column("Reason")
        
        for sig in recent_signals:
            sig_type = sig.signal_type.value
            color = "green" if "long" in sig_type.lower() else "red"
            if "exit" in sig_type.lower():
                color = "yellow"
            
            table.add_row(
                sig.timestamp.strftime("%Y-%m-%d %H:%M"),
                f"[{color}]{sig_type}[/{color}]",
                f"${float(sig.price):.6f}",
                f"${float(sig.stop_loss):.6f}" if sig.stop_loss else "N/A",
                sig.exit_reason or "",
            )
        
        console.print(table)
        
        if save:
            with get_session() as session:
                for sig in signals:
                    db_signal = Signal(
                        pool_id=pool_id,
                        strategy_name=strategy.name,
                        signal_type=sig.signal_type.value,
                        direction=sig.side.value,
                        timestamp=sig.timestamp,
                        price=sig.price,
                        stop_loss=sig.stop_loss,
                    )
                    session.add(db_signal)
            
            console.print(f"[green]Saved {len(signals)} signals[/green]")


@app.command("list")
def list_signals(
    pool: Optional[str] = typer.Option(None, "--pool", "-p", help="Pool address"),
    limit: int = typer.Option(50, "--limit", "-n", help="Max signals to show"),
) -> None:
    """List recent signals from database."""
    init_db()
    
    with get_session() as session:
        query = session.query(Signal).order_by(Signal.timestamp.desc())
        
        if pool:
            p = session.query(Pool).filter(Pool.address == pool).first()
            if p:
                query = query.filter(Signal.pool_id == p.id)
        
        signals = query.limit(limit).all()
        
        if not signals:
            console.print("[yellow]No signals found[/yellow]")
            return
        
        table = Table(title="Recent Signals")
        table.add_column("Time")
        table.add_column("Pool")
        table.add_column("Type")
        table.add_column("Direction")
        table.add_column("Price", justify="right")
        
        for sig in signals:
            pool_obj = session.query(Pool).filter(Pool.id == sig.pool_id).first()
            pool_name = pool_obj.name[:20] if pool_obj else "Unknown"
            
            table.add_row(
                sig.timestamp.strftime("%Y-%m-%d %H:%M"),
                pool_name,
                sig.signal_type,
                sig.direction,
                f"${float(sig.price):.6f}",
            )
        
        console.print(table)
