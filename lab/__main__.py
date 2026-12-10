"""Main CLI entry point for TRAMA Solana Lab."""

import typer
from rich.console import Console

from lab.commands import backtest, fetch, quote, signals, universe
from lab.db import init_db

console = Console()
app = typer.Typer(
    name="trama-lab",
    help="Backtest & signal lab for Solana DEX pools",
    no_args_is_help=True,
)

app.add_typer(universe.app, name="universe", help="Manage pool universe")
app.add_typer(fetch.app, name="fetch", help="Fetch OHLCV data")
app.add_typer(backtest.app, name="backtest", help="Run backtests")
app.add_typer(signals.app, name="signals", help="Generate signals")
app.add_typer(quote.app, name="quote", help="Jupiter quote checking")


@app.command()
def init() -> None:
    """Initialize the database."""
    init_db()
    console.print("[green]Database initialized[/green]")


@app.command()
def version() -> None:
    """Show version information."""
    from lab import __version__
    console.print(f"trama-solana-lab v{__version__}")


if __name__ == "__main__":
    app()
