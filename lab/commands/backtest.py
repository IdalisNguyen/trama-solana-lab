"""Backtest command - run backtests on pool data."""

from datetime import date

import pandas as pd
import typer
from rich.console import Console
from rich.table import Table

from lab.backtest import BacktestEngine
from lab.db import BacktestRun, Candle, Pool, Trade, get_session, init_db
from lab.pinned import DEFAULT_FROM, DEFAULT_TO, clip_frame, parse_iso_date, read_pinned_addresses
from lab.strategy import (
    DipDeskLongStrategy,
    DipDeskShortStrategy,
    EMACrossStrategy,
    MultiTimeframeData,
)

console = Console()
app = typer.Typer(help="Run backtests")


def load_mtf_data(
    session,
    pool_id: str,
    start: date | None = None,
    end: date | None = None,
) -> MultiTimeframeData | None:
    """Load multi-timeframe data from database."""
    dfs = {}

    for tf in ["15m", "1h", "4h", "1d"]:
        candles = session.query(Candle).filter(
            Candle.pool_id == pool_id,
            Candle.timeframe == tf,
        ).order_by(Candle.timestamp.asc()).all()

        if not candles:
            return None

        frame = clip_frame(pd.DataFrame([
            {
                "timestamp": c.timestamp,
                "open": float(c.open),
                "high": float(c.high),
                "low": float(c.low),
                "close": float(c.close),
                "volume": float(c.volume),
            }
            for c in candles
        ]), start, end)
        if frame.empty:
            return None
        dfs[tf] = frame

    return MultiTimeframeData(
        df_15m=dfs["15m"],
        df_1h=dfs["1h"],
        df_4h=dfs["4h"],
        df_1d=dfs["1d"],
    )


@app.command("run")
def run_backtest(
    pool: str | None = typer.Option(None, "--pool", "-p", help="Pool address"),
    all_pools: bool = typer.Option(False, "--all", "-a", help="Backtest all pools"),
    pinned: bool = typer.Option(False, "--pinned", help="Backtest universe/pools.txt"),
    capital: float = typer.Option(1000.0, "--capital", "-c", help="Initial capital USD"),
    fee_bps: float = typer.Option(30.0, "--fee", help="Fee in basis points"),
    slippage_bps: float = typer.Option(30.0, "--slippage", help="Slippage in basis points"),
    strategy_name: str = typer.Option("dip_long", "--strategy", "-s",
        help="Strategy: dip_long, dip_short, ema_cross"),
    enable_shorts: bool = typer.Option(False, "--shorts", help="Enable shorts (ema_cross only)"),
    save: bool = typer.Option(False, "--save", help="Save results to database"),
    from_date: str | None = typer.Option(None, "--from", help="First day YYYY-MM-DD UTC"),
    to_date: str | None = typer.Option(None, "--to", help="Last day YYYY-MM-DD UTC"),
) -> None:
    """Run backtest with selected strategy."""
    init_db()

    pools_to_test: list[Pool] = []

    with get_session() as session:
        if pool:
            p = session.query(Pool).filter(Pool.address == pool).first()
            if not p:
                console.print(f"[red]Pool {pool} not found[/red]")
                raise typer.Exit(1)
            pools_to_test = [p]
        elif pinned or all_pools:
            query = session.query(Pool)
            if pinned:
                addresses = read_pinned_addresses()
                found = {
                    p.address: p
                    for p in query.filter(Pool.address.in_(addresses)).all()
                }
                missing = [address for address in addresses if address not in found]
                for address in missing:
                    console.print(f"[yellow]Skipping {address}: not loaded. Run 'universe load'.[/yellow]")
                pools_to_test = [found[address] for address in addresses if address in found]
            else:
                pools_to_test = query.all()
        else:
            console.print("[yellow]Specify --pool, --pinned, or --all[/yellow]")
            raise typer.Exit(1)

        if from_date or to_date or pinned:
            window_start = parse_iso_date(from_date) if from_date else DEFAULT_FROM
            window_end = parse_iso_date(to_date) if to_date else DEFAULT_TO
            console.print(
                f"[blue]Window {window_start.isoformat()} to {window_end.isoformat()} UTC[/blue]"
            )
        else:
            window_start = None
            window_end = None

        pool_ids = [(p.id, p.address, p.name, p.reserve_usd) for p in pools_to_test]

    if not pool_ids:
        console.print("[yellow]No pools found[/yellow]")
        return

    if strategy_name == "dip_long":
        strategy = DipDeskLongStrategy()
    elif strategy_name == "dip_short":
        strategy = DipDeskShortStrategy()
    elif strategy_name == "ema_cross":
        strategy = EMACrossStrategy(enable_shorts=enable_shorts)
    else:
        console.print(f"[red]Unknown strategy: {strategy_name}[/red]")
        console.print("Available: dip_long, dip_short, ema_cross")
        raise typer.Exit(1)

    results_table = Table(title=f"Backtest Results ({strategy.name})")
    results_table.add_column("Pool", style="cyan")
    results_table.add_column("Trades", justify="right")
    results_table.add_column("Win Rate", justify="right")
    results_table.add_column("Return % (gross)", justify="right")
    results_table.add_column("Return % (net)", justify="right")
    results_table.add_column("Max DD %", justify="right")
    results_table.add_column("Long PnL", justify="right")
    results_table.add_column("Short PnL", justify="right")

    total_trades = 0
    total_pnl_gross = 0.0
    total_pnl_net = 0.0

    for pool_id, _address, name, liquidity in pool_ids:
        with get_session() as session:
            if strategy_name in ("dip_long", "dip_short"):
                mtf_data = load_mtf_data(session, pool_id, window_start, window_end)
                if mtf_data is None:
                    console.print(f"[yellow]Skipping {name}: missing MTF data[/yellow]")
                    continue

                if len(mtf_data.df_15m) < 100:
                    console.print(f"[yellow]Skipping {name}: only {len(mtf_data.df_15m)} 15m candles[/yellow]")
                    continue

                engine = BacktestEngine(
                    initial_capital=capital,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    pool_liquidity_usd=liquidity,
                )

                result = engine.run_mtf(mtf_data, strategy)
            else:
                candles = session.query(Candle).filter(
                    Candle.pool_id == pool_id,
                    Candle.timeframe == "4h",
                ).order_by(Candle.timestamp.asc()).all()

                if len(candles) < 50:
                    console.print(f"[yellow]Skipping {name}: only {len(candles)} candles[/yellow]")
                    continue

                df = clip_frame(pd.DataFrame([
                    {
                        "timestamp": c.timestamp,
                        "open": float(c.open),
                        "high": float(c.high),
                        "low": float(c.low),
                        "close": float(c.close),
                        "volume": float(c.volume),
                    }
                    for c in candles
                ]), window_start, window_end)
                if len(df) < 50:
                    console.print(f"[yellow]Skipping {name}: only {len(df)} candles in window[/yellow]")
                    continue

                engine = BacktestEngine(
                    initial_capital=capital,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    pool_liquidity_usd=liquidity,
                )

                result = engine.run(df, strategy)

        gross_ret = result.total_return_pct_no_cost
        net_ret = result.total_return_pct

        gross_color = "green" if gross_ret > 0 else "red"
        net_color = "green" if net_ret > 0 else "red"

        results_table.add_row(
            name[:25],
            str(result.num_trades),
            f"{result.win_rate:.1f}%",
            f"[{gross_color}]{gross_ret:+.1f}%[/{gross_color}]",
            f"[{net_color}]{net_ret:+.1f}%[/{net_color}]",
            f"{result.max_drawdown_pct:.1f}%",
            f"${result.long_stats.total_pnl:+.0f}",
            f"${result.short_stats.total_pnl:+.0f}" if result.short_stats.num_trades > 0 else "N/A",
        )

        total_trades += result.num_trades
        total_pnl_gross += result.long_stats.total_pnl_no_cost + result.short_stats.total_pnl_no_cost
        total_pnl_net += result.long_stats.total_pnl + result.short_stats.total_pnl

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
                        metadata_json={"side": t.side.value, "r_multiple": t.r_multiple},
                    )
                    session.add(trade)

    console.print(results_table)

    console.print(f"\n[bold]Totals:[/bold] {total_trades} trades, "
                  f"Gross PnL: ${total_pnl_gross:+,.0f}, Net PnL: ${total_pnl_net:+,.0f}")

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
        table.add_column("Return % (net)", justify="right")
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
