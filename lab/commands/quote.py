"""Quote command - check Jupiter quotes for execution feasibility."""

import asyncio

import typer
from rich.console import Console
from rich.table import Table

from lab.jupiter import JupiterClient
from lab.jupiter.client import KNOWN_DECIMALS, USDC_MINT, ExecutionChecker

console = Console()
app = typer.Typer(help="Jupiter quote checking")


COMMON_TOKENS = {
    "SOL": ("So11111111111111111111111111111111111111112", 9),
    "USDC": (USDC_MINT, 6),
    "BONK": ("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263", 5),
    "JUP": ("JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN", 6),
    "RAY": ("4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R", 6),
    "ORCA": ("orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE", 6),
    "cbBTC": ("cbbtcf3aa214zXHbiAZQwf4122FBYbraNdFqgw4iMij", 8),
}


def resolve_decimals(token_mint: str, decimals_opt: int | None) -> int:
    """Resolve token decimals from option, known map, or DB."""
    if decimals_opt is not None:
        return decimals_opt

    if token_mint in KNOWN_DECIMALS:
        return KNOWN_DECIMALS[token_mint]

    try:
        from lab.db import Pool, get_session, init_db
        init_db()
        with get_session() as session:
            pool = (
                session.query(Pool)
                .filter(
                    (Pool.base_token_address == token_mint)
                    | (Pool.quote_token_address == token_mint)
                )
                .first()
            )
            if pool and hasattr(pool, "base_token_decimals"):
                if pool.base_token_address == token_mint and pool.base_token_decimals:
                    return int(pool.base_token_decimals)
                if pool.quote_token_address == token_mint and pool.quote_token_decimals:
                    return int(pool.quote_token_decimals)
    except Exception:
        pass

    console.print(
        "[yellow]Warning: decimals unknown; defaulting to 9. "
        "Pass --decimals for accuracy (cbBTC=8, most SPL=6/9).[/yellow]"
    )
    return 9


async def _get_quote(
    token_mint: str,
    amount_usdc: float,
    is_buy: bool,
    decimals: int,
) -> None:
    """Get a Jupiter quote."""
    console.print("[blue]Fetching Jupiter quote...[/blue]")
    console.print(f"  Token: {token_mint}")
    console.print(f"  Amount: ${amount_usdc:,.2f} USDC")
    console.print(f"  Direction: {'Buy' if is_buy else 'Sell'}")
    console.print(f"  Decimals: {decimals}")

    async with JupiterClient() as client:
        try:
            if is_buy:
                quote = await client.get_usdc_to_token_quote(
                    token_mint=token_mint,
                    usdc_amount=amount_usdc,
                    token_decimals=decimals,
                )
            else:
                # --amount is a USDC notional. ExactOut asks Jupiter how many
                # tokens must be sold to receive that many USDC, instead of
                # treating the USDC number as a token quantity.
                quote = await client.get_quote(
                    input_mint=token_mint,
                    output_mint=USDC_MINT,
                    amount=int(round(amount_usdc * 1_000_000)),
                    swap_mode="ExactOut",
                )
                tokens_in = quote.input_amount / (10 ** decimals)
                usdc_out = quote.output_amount / 1_000_000
                console.print(f"  Tokens sold: {tokens_in:.8f}")
                console.print(f"  USDC out: ${usdc_out:,.2f}")

            console.print("\n[green]Quote received:[/green]")
            console.print(f"  Input: {quote.input_amount:,} (smallest units)")
            console.print(f"  Output: {quote.output_amount:,} (smallest units)")
            console.print(f"  Price Impact: {quote.price_impact_pct:.4f}%")
            console.print(f"  Routes: {len(quote.route_plan)}")

            if quote.route_plan:
                console.print("\n  Route details:")
                for i, step in enumerate(quote.route_plan):
                    swap = step.get("swapInfo", {})
                    console.print(f"    {i+1}. {swap.get('label', 'Unknown')} - {swap.get('ammKey', '')[:12]}...")

        except Exception as e:
            console.print(f"[red]Error: {e}[/red]")


def _fmt_price(value: float) -> str:
    """Two decimals for prices >= 1, eight significant digits below."""
    if abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:.8g}"


async def _check_execution(
    token_mint: str,
    candle_price: float,
    amount_usdc: float,
    decimals: int,
    is_entry: bool,
) -> None:
    """Check execution feasibility."""
    console.print("[blue]Checking execution feasibility...[/blue]")
    console.print(f"  Decimals: {decimals}")

    async with JupiterClient() as client:
        checker = ExecutionChecker(client)

        result = await checker.check_execution(
            token_mint=token_mint,
            candle_price=candle_price,
            position_size_usdc=amount_usdc,
            is_entry=is_entry,
            token_decimals=decimals,
        )

        table = Table(title="Execution Check")
        table.add_column("Metric")
        table.add_column("Value", justify="right")

        table.add_row("Direction", result.get("direction", "entry"))
        table.add_row("Candle Price", _fmt_price(result["candle_price"]))
        table.add_row("Token Decimals", str(decimals))

        if result.get("jupiter_price") is not None:
            table.add_row("Jupiter Price", _fmt_price(result["jupiter_price"]))
            table.add_row("Price Difference", f"{result['price_diff_pct']:+.2f}%")
            table.add_row("Price Impact", f"{result['price_impact_pct']:.4f}%")

            executable = result["is_executable"]
            status = "[green]YES[/green]" if executable else "[red]NO[/red]"
            table.add_row("Executable (<2% diff)", status)
        else:
            table.add_row("Error", result.get("error", "Unknown"))

        console.print(table)


@app.command("get")
def get_quote(
    token: str = typer.Argument(..., help="Token mint address"),
    amount: float = typer.Option(1000.0, "--amount", "-a", help="Amount in USDC"),
    sell: bool = typer.Option(False, "--sell", "-s", help="Sell instead of buy"),
    decimals: int | None = typer.Option(None, "--decimals", "-d", help="Token decimals (e.g. 8 for cbBTC)"),
) -> None:
    """Get a Jupiter swap quote (no execution)."""
    resolved = resolve_decimals(token, decimals)
    asyncio.run(_get_quote(token, amount, not sell, resolved))


@app.command("check")
def check_execution(
    token: str = typer.Argument(..., help="Token mint address"),
    price: float = typer.Argument(..., help="Candle price to compare"),
    amount: float = typer.Option(1000.0, "--amount", "-a", help="Position size USDC"),
    decimals: int | None = typer.Option(None, "--decimals", "-d", help="Token decimals (e.g. 8 for cbBTC, 6 for PUMP)"),
    exit_quote: bool = typer.Option(False, "--exit", help="Check exit (sell) instead of entry"),
) -> None:
    """Compare candle price with Jupiter quote."""
    resolved = resolve_decimals(token, decimals)
    asyncio.run(_check_execution(token, price, amount, resolved, not exit_quote))


@app.command("tokens")
def show_tokens() -> None:
    """Show common token addresses and decimals."""
    table = Table(title="Common Solana Tokens")
    table.add_column("Token")
    table.add_column("Mint Address")
    table.add_column("Decimals", justify="right")

    for name, (mint, dec) in COMMON_TOKENS.items():
        table.add_row(name, mint, str(dec))

    for mint, dec in KNOWN_DECIMALS.items():
        if mint not in {m for _, (m, _) in COMMON_TOKENS.items()}:
            table.add_row("?", mint[:20] + "...", str(dec))

    console.print(table)
    console.print("\n[dim]Use --decimals when checking non-SOL tokens (cbBTC=8, most SPL=6)[/dim]")
