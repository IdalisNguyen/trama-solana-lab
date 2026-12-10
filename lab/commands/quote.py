"""Quote command - check Jupiter quotes for execution feasibility."""

import asyncio
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from lab.jupiter import JupiterClient
from lab.jupiter.client import ExecutionChecker, USDC_MINT

console = Console()
app = typer.Typer(help="Jupiter quote checking")


async def _get_quote(
    token_mint: str,
    amount_usdc: float,
    is_buy: bool,
) -> None:
    """Get a Jupiter quote."""
    console.print(f"[blue]Fetching Jupiter quote...[/blue]")
    console.print(f"  Token: {token_mint}")
    console.print(f"  Amount: ${amount_usdc:,.2f} USDC")
    console.print(f"  Direction: {'Buy' if is_buy else 'Sell'}")
    
    async with JupiterClient() as client:
        try:
            quote = await client.get_usdc_quote(
                token_mint=token_mint,
                usdc_amount=amount_usdc,
                is_buy=is_buy,
            )
            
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


async def _check_execution(
    token_mint: str,
    candle_price: float,
    amount_usdc: float,
) -> None:
    """Check execution feasibility."""
    console.print(f"[blue]Checking execution feasibility...[/blue]")
    
    async with JupiterClient() as client:
        checker = ExecutionChecker(client)
        
        result = await checker.check_execution(
            token_mint=token_mint,
            candle_price=candle_price,
            position_size_usdc=amount_usdc,
            is_entry=True,
        )
        
        table = Table(title="Execution Check")
        table.add_column("Metric")
        table.add_column("Value", justify="right")
        
        table.add_row("Candle Price", f"${result['candle_price']:.8f}")
        
        if result.get("jupiter_price"):
            table.add_row("Jupiter Price", f"${result['jupiter_price']:.8f}")
            table.add_row("Price Difference", f"{result['price_diff_pct']:+.4f}%")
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
) -> None:
    """Get a Jupiter swap quote (no execution)."""
    asyncio.run(_get_quote(token, amount, not sell))


@app.command("check")
def check_execution(
    token: str = typer.Argument(..., help="Token mint address"),
    price: float = typer.Argument(..., help="Candle price to compare"),
    amount: float = typer.Option(1000.0, "--amount", "-a", help="Position size USDC"),
) -> None:
    """Compare candle price with Jupiter quote."""
    asyncio.run(_check_execution(token, price, amount))


@app.command("tokens")
def show_tokens() -> None:
    """Show common token addresses."""
    table = Table(title="Common Solana Tokens")
    table.add_column("Token")
    table.add_column("Mint Address")
    
    tokens = [
        ("USDC", USDC_MINT),
        ("SOL", "So11111111111111111111111111111111111111112"),
        ("BONK", "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"),
        ("JUP", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"),
        ("RAY", "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"),
        ("ORCA", "orcaEKTdK7LKz57vaAYr9QeNsVEPfiu6QeMU1kektZE"),
    ]
    
    for name, mint in tokens:
        table.add_row(name, mint)
    
    console.print(table)
    console.print("\n[dim]Use these addresses with the quote commands[/dim]")
