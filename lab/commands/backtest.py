"""Backtest command - run backtests on pool data."""

from typing import Optional

import typer
from rich.console import Console
from rich.table import Table
import pandas as pd

from lab.config import get_settings
from lab.db import get_session, init_db, Pool, Candle, BacktestRun, Trade
from lab.backtest import BacktestEngine
from lab.strategy import EMACrossStrategy

console = Console()
app = typer.Typer(help="Run backtests")


@app.command("run")
def run_backtest(
    pool: Optional[str] = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Backtest all pools"),
    capital: float = typer.Option(1000.0, "--capital", "-c", help="Initial capital USD"),
    fee_bps: float = typer.Option(30.0, "--fee", help="Fee in basis points"),
    slippage_bps: float = typer.Option(30.0, "--slippage", help="Slippage in basis points"),
    enable_shorts: bool = typer.Option(False, "--shorts", "-s", help="Enable short positions"),
    save: bool = typer.Option(False, "--save", help="Save results to database"),
) -> None:
    """Run backtest with example EMA cross strategy."""
    init_db()
    
    pools_to_test: list[Pool] = []
    
    with get_session() as session:
        if pool:
            p = session.query(Pool).filter(Pool.address == pool).first()
            if not p:
                console.print(f"[red]Pool {pool} not found[/red]")
                raise typer.Exit(1)
            pools_to_test = [p]
        elif all_pools:
            pools_to_test = session.query(Pool).all()
        else:
            console.print("[yellow]Specify --pool or --all[/yellow]")
            raise typer.Exit(1)
        
        pool_ids = [(p.id, p.address, p.name, p.reserve_usd) for p in pools_to_test]
    
    if not pool_ids:
        console.print("[yellow]No pools found[/yellow]")
        return
    
    strategy = EMACrossStrategy(enable_shorts=enable_shorts)
    results_table = Table(title="Backtest Results")
    results_table.add_column("Pool", style="cyan")
    results_table.add_column("Trades", justify="right")
    results_table.add_column("Win Rate", justify="right")
    results_table.add_column("Return %", justify="right")
    results_table.add_column("Return % (no cost)", justify="right")
    results_table.add_column("Max DD %", justify="right")
    results_table.add_column("Long PnL", justify="right")
    results_table.add_column("Short PnL", justify="right")
    
    for pool_id, address, name, liquidity in pool_ids:
        with get_session() as session:
            candles = session.query(Candle).filter(
                Candle.pool_id == pool_id,
                Candle.timeframe == "4h",
            ).order_by(Candle.timestamp.asc()).all()
            
            if len(candles) < 50:
                console.print(f"[yellow]Skipping {name}: only {len(candles)} candles[/yellow]")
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
        
        engine = BacktestEngine(
            initial_capital=capital,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            pool_liquidity_usd=liquidity,
        )
        
        result = engine.run(df, strategy)
        
        ret_color = "green" if result.total_return_pct > 0 else "red"
        
        results_table.add_row(
            name[:25],
            str(result.num_trades),
            f"{result.win_rate:.1f}%",
            f"[{ret_color}]{result.total_return_pct:+.1f}%[/{ret_color}]",
            f"{result.total_return_pct_no_cost:+.1f}%",
            f"{result.max_drawdown_pct:.1f}%",
            f"${result.long_stats.total_pnl:+.0f}",
            f"${result.short_stats.total_pnl:+.0f}" if result.short_stats.num_trades > 0 else "N/A",
        )
        
        if save:
            with get_session() as session:
                run = BacktestRun(
                    pool_id=pool_id,
                    strategy_name=result.strategy_name,
                    strategy_params=result.strategy_params,
                    start_date=result.start_date,
                    end_date=result.end_date,
                    initial_capital=result.initial_capital,
                    final_capital=result.final_capital,
                    total_return_pct=result.total_return_pct,
                    win_rate=result.win_rate,
                    profit_factor=result.profit_factor,
                    max_drawdown_pct=result.max_drawdown_pct,
                    num_trades=result.num_trades,
                    total_return_pct_no_cost=result.total_return_pct_no_cost,
                    win_rate_no_cost=result.win_rate_no_cost,
                    profit_factor_no_cost=result.profit_factor_no_cost,
                    max_drawdown_pct_no_cost=result.max_drawdown_pct_no_cost,
                    fee_bps=result.fee_bps,
                    slippage_bps=result.slippage_bps,
                )
                session.add(run)
                session.flush()
                
                for t in result.trades:
                    trade = Trade(
                        backtest_run_id=run.id,
                        entry_time=t.entry_time,
                        exit_time=t.exit_time,
                        entry_price=t.entry_price,
                        exit_price=t.exit_price,
                        position_size=t.position_size,
                        pnl=t.pnl,
                        pnl_pct=t.pnl_pct,
                        pnl_no_cost=t.pnl_no_cost,
                        exit_reason=t.exit_reason,
                        fees_paid=t.fees_paid,
                        slippage_cost=t.slippage_cost,
                        metadata_json={"side": t.side.value},
                    )
                    session.add(trade)
    
    console.print(results_table)
    
    if save:
        console.print("[green]Results saved to database[/green]")


@app.command("history")
def history(
    limit: int = typer.Option(20, "--limit", "-n", help="Number of runs to show"),
) -> None:
    """Show backtest run history."""
    init_db()
    
    with get_session() as session:
        runs = session.query(BacktestRun).order_by(
            BacktestRun.created_at.desc()
        ).limit(limit).all()
        
        if not runs:
            console.print("[yellow]No backtest runs found[/yellow]")
            return
        
        table = Table(title="Backtest History")
        table.add_column("Date", style="dim")
        table.add_column("Pool")
        table.add_column("Strategy")
        table.add_column("Trades", justify="right")
        table.add_column("Return %", justify="right")
        table.add_column("Win Rate", justify="right")
        
        for run in runs:
            pool = session.query(Pool).filter(Pool.id == run.pool_id).first()
            pool_name = pool.name[:20] if pool else "Unknown"
            
            ret_color = "green" if run.total_return_pct > 0 else "red"
            
            table.add_row(
                run.created_at.strftime("%Y-%m-%d %H:%M"),
                pool_name,
                run.strategy_name,
                str(run.num_trades),
                f"[{ret_color}]{run.total_return_pct:+.1f}%[/{ret_color}]",
                f"{run.win_rate:.1f}%",
            )
        
        console.print(table)
