"""Signals command - generate and display trading signals."""


import pandas as pd
import typer
from rich.console import Console
from rich.table import Table

from lab.db import Candle, Pool, Signal, get_session, init_db
from lab.strategy import (
    DipDeskLongStrategy,
    DipDeskShortStrategy,
    EMACrossStrategy,
    MultiTimeframeData,
)

console = Console()
app = typer.Typer(help="Generate and view signals")


def load_mtf_data(session, pool_id: str) -> MultiTimeframeData | None:
    """Load multi-timeframe data from database."""
    dfs = {}

    for tf in ["15m", "1h", "4h", "1d"]:
        candles = session.query(Candle).filter(
            Candle.pool_id == pool_id,
            Candle.timeframe == tf,
        ).order_by(Candle.timestamp.asc()).all()

        if not candles:
            return None

        dfs[tf] = pd.DataFrame([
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

    return MultiTimeframeData(
        df_15m=dfs["15m"],
        df_1h=dfs["1h"],
        df_4h=dfs["4h"],
        df_1d=dfs["1d"],
    )


@app.command("generate")
def generate(
    pool: str | None = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Generate for all pools"),
    strategy_name: str = typer.Option("dip_long", "--strategy", "-s",
        help="Strategy: dip_long, dip_short, ema_cross"),
    enable_shorts: bool = typer.Option(False, "--shorts", help="Enable shorts (ema_cross only)"),
    save: bool = typer.Option(False, "--save", help="Save signals to database"),
) -> None:
    """Generate signals using selected strategy."""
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

    if strategy_name == "dip_long":
        strategy = DipDeskLongStrategy()
    elif strategy_name == "dip_short":
        strategy = DipDeskShortStrategy()
    elif strategy_name == "ema_cross":
        strategy = EMACrossStrategy(enable_shorts=enable_shorts)
    else:
        console.print(f"[red]Unknown strategy: {strategy_name}[/red]")
        raise typer.Exit(1)

    total_signals = 0

    for pool_id, _address, name in pool_data:
        console.print(f"\n[blue]Signals for {name} ({strategy.name})[/blue]")

        with get_session() as session:
            if strategy_name in ("dip_long", "dip_short"):
                mtf_data = load_mtf_data(session, pool_id)
                if mtf_data is None:
                    console.print("[yellow]Missing MTF data[/yellow]")
                    continue

                if len(mtf_data.df_15m) < 100:
                    console.print("[yellow]Insufficient 15m data[/yellow]")
                    continue

                prepared = strategy.prepare_mtf(mtf_data)
                signals = strategy.generate_signals_mtf(prepared)
            else:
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

        total_signals += len(signals)
        console.print(f"Total: {len(signals)} signals, showing last {len(recent_signals)}")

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

    console.print(f"\n[bold]Total signals generated: {total_signals}[/bold]")


@app.command("list")
def list_signals(
    pool: str | None = typer.Option(None, "--pool", "-p", help="Pool address"),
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
        table.add_column("Strategy")
        table.add_column("Type")
        table.add_column("Direction")
        table.add_column("Price", justify="right")

        for sig in signals:
            pool_obj = session.query(Pool).filter(Pool.id == sig.pool_id).first()
            pool_name = pool_obj.name[:20] if pool_obj else "Unknown"

            table.add_row(
                sig.timestamp.strftime("%Y-%m-%d %H:%M"),
                pool_name,
                sig.strategy_name,
                sig.signal_type,
                sig.direction,
                f"${float(sig.price):.6f}",
            )

        console.print(table)
