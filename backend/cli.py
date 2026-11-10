"""
Verdict CLI — command line interface for running evaluations.

Commands:
    verdict run      run a test suite against an agent
    verdict compare  compare two runs and detect regressions
    verdict report   show recent run history
    verdict list     list available adapters and test suites
    verdict serve    start the dashboard API server

Usage:
    python cli.py run --suite test_suites/aria_sql.json --target aria
    python cli.py compare --run-a run_001 --run-b run_002
    python cli.py report --last 10
    python cli.py list
    python cli.py serve
"""

import asyncio
import sys
import os
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box

console = Console()

# ensure backend/ is on the path
sys.path.insert(0, str(Path(__file__).parent))

# register all adapters
import adapters.aria
import adapters.codesentinel
import adapters.lusitania


# ── CLI group ─────────────────────────────────────────────────────────────────

@click.group()
def cli():
    """Verdict — agent evaluation framework."""
    pass


# ── verdict run ───────────────────────────────────────────────────────────────

@cli.command()
@click.option("--suite",  "-s", required=True, help="Path to JSON test suite file")
@click.option("--target", "-t", required=True, help="Agent adapter name (aria, codesentinel, mock)")
@click.option("--tags",         multiple=True,  help="Only run cases with these tags")
@click.option("--id",           multiple=True,  help="Only run specific case IDs")
@click.option("--run-id",       default=None,   help="Custom run ID")
@click.option("--no-save",      is_flag=True,   help="Don't save results to SQLite")
@click.option("--quiet", "-q",  is_flag=True,   help="Suppress per-case output")
def run(suite, target, tags, id, run_id, no_save, quiet):
    """Run a test suite against an agent."""
    from adapters.base import get_adapter
    from core.runner import run_suite, check_regression
    from store.database import init_db

    # verify suite file exists
    suite_path = Path(suite)
    if not suite_path.exists():
        console.print(f"[red]Error:[/red] Suite not found: {suite}")
        sys.exit(1)

    # get adapter
    try:
        adapter = get_adapter(target)
    except ValueError as e:
        console.print(f"[red]Error:[/red] {e}")
        sys.exit(1)

    if not no_save:
        init_db()

    # run
    try:
        summary, results = asyncio.run(run_suite(
            suite_path = str(suite_path),
            adapter    = adapter,
            run_id     = run_id,
            tags       = list(tags) or None,
            ids        = list(id)   or None,
            verbose    = not quiet,
            save       = not no_save,
        ))
    except Exception as e:
        console.print(f"[red]Run failed:[/red] {e}")
        sys.exit(1)

    # print rich summary table
    _print_run_summary(summary, results)

    # regression check
    if not no_save:
        is_regression, report = check_regression(summary.suite)
        if is_regression and report:
            console.print()
            console.print(Panel(
                f"[bold red]⚠ Regression detected[/bold red]\n"
                f"Score dropped [red]{report.score_delta:.3f}[/red] vs previous run\n"
                f"Affected cases: {len(report.regressions)}\n"
                f"Run [bold]verdict compare --run-a {report.run_a} --run-b {report.run_b}[/bold] for details",
                border_style="red",
            ))
        elif report:
            console.print(f"\n[green]✓[/green] No regression vs previous run (delta: {report.score_delta:+.3f})")


# ── verdict compare ───────────────────────────────────────────────────────────

@cli.command()
@click.option("--run-a", required=True, help="Earlier run ID")
@click.option("--run-b", required=True, help="Later run ID")
def compare(run_a, run_b):
    """Compare two runs and show what changed."""
    from store.database import compare_runs, get_run, init_db

    init_db()
    report = compare_runs(run_a, run_b)

    if not report:
        console.print(f"[red]Error:[/red] Could not compare runs. Check that both IDs exist.")
        sys.exit(1)

    # header
    run_a_data = get_run(run_a)
    run_b_data = get_run(run_b)

    delta_color = "red" if report.score_delta < -0.05 else "green" if report.score_delta > 0.05 else "yellow"
    delta_arrow = "↓" if report.score_delta < 0 else "↑" if report.score_delta > 0 else "→"

    console.print()
    console.print(Panel(
        f"[bold]Comparing runs — {report.suite}[/bold]\n\n"
        f"  Run A: {run_a}  ({run_a_data.timestamp[:19] if run_a_data else '?'})  score: {f'{run_a_data.mean_score:.3f}' if run_a_data else '?'}\n"
        f"  Run B: {run_b}  ({run_b_data.timestamp[:19] if run_b_data else '?'})  score: {f'{run_b_data.mean_score:.3f}' if run_b_data else '?'}\n\n"
        f"  Delta: [{delta_color}]{delta_arrow} {report.score_delta:+.3f}[/{delta_color}]  "
        f"{'[bold red]REGRESSION[/bold red]' if report.is_regression else '[green]OK[/green]'}",
        border_style="red" if report.is_regression else "green",
    ))

    # regressions
    if report.regressions:
        console.print("\n[bold red]Regressions[/bold red]")
        t = Table(box=box.SIMPLE)
        t.add_column("Test case",  style="dim")
        t.add_column("Score A",    justify="right")
        t.add_column("Score B",    justify="right")
        t.add_column("Delta",      justify="right")
        for r in report.regressions:
            t.add_row(
                r["test_case_id"],
                f"{r['score_a']:.3f}",
                f"{r['score_b']:.3f}",
                f"[red]{r['delta']:+.3f}[/red]",
            )
        console.print(t)

    # improvements
    if report.improvements:
        console.print("\n[bold green]Improvements[/bold green]")
        t = Table(box=box.SIMPLE)
        t.add_column("Test case",  style="dim")
        t.add_column("Score A",    justify="right")
        t.add_column("Score B",    justify="right")
        t.add_column("Delta",      justify="right")
        for r in report.improvements:
            t.add_row(
                r["test_case_id"],
                f"{r['score_a']:.3f}",
                f"{r['score_b']:.3f}",
                f"[green]{r['delta']:+.3f}[/green]",
            )
        console.print(t)

    console.print(f"\n[dim]Stable: {len(report.stable)} test cases[/dim]")


# ── verdict report ────────────────────────────────────────────────────────────

@cli.command()
@click.option("--last",  "-n", default=10,  help="Number of recent runs to show")
@click.option("--suite", "-s", default=None, help="Filter by suite name")
def report(last, suite):
    """Show recent run history."""
    from store.database import list_runs, init_db

    init_db()
    runs = list_runs(suite=suite, limit=last)

    if not runs:
        console.print("[dim]No runs found.[/dim]")
        return

    t = Table(title="Verdict — run history", box=box.SIMPLE_HEAD)
    t.add_column("Run ID",     style="dim", no_wrap=True)
    t.add_column("Suite",      style="bold")
    t.add_column("Target")
    t.add_column("Date",       style="dim")
    t.add_column("Score",      justify="right")
    t.add_column("Pass rate",  justify="right")
    t.add_column("Cases",      justify="right")
    t.add_column("Tokens",     justify="right", style="dim")

    for run in runs:
        score_color = "green" if run.mean_score >= 0.8 else "yellow" if run.mean_score >= 0.6 else "red"
        t.add_row(
            run.run_id,
            run.suite,
            run.target,
            run.timestamp[:16],
            f"[{score_color}]{run.mean_score:.3f}[/{score_color}]",
            f"{run.pass_rate:.0%}",
            f"{run.passed_cases}/{run.total_cases}",
            f"{run.total_tokens:,}",
        )

    console.print(t)


# ── verdict list ──────────────────────────────────────────────────────────────

@cli.command(name="list")
@click.option("--suites-dir", default="test_suites", help="Directory to scan for test suites")
def list_cmd(suites_dir):
    """List available adapters and test suites."""
    from adapters.base import list_adapters

    console.print("\n[bold]Adapters[/bold]")
    for name in list_adapters():
        console.print(f"  [green]•[/green] {name}")

    console.print("\n[bold]Test suites[/bold]")
    suite_dir = Path(suites_dir)
    if suite_dir.exists():
        for f in sorted(suite_dir.glob("*.json")):
            try:
                import json
                data = json.loads(f.read_text())
                n    = len(data.get("cases", []))
                desc = data.get("description", "")
                console.print(f"  [green]•[/green] {f.name}  [dim]({n} cases — {desc})[/dim]")
            except Exception:
                console.print(f"  [yellow]•[/yellow] {f.name}  [dim](could not parse)[/dim]")
    else:
        console.print(f"  [dim]No test_suites/ directory found[/dim]")


# ── verdict serve ─────────────────────────────────────────────────────────────

@cli.command()
@click.option("--port", "-p", default=8080, help="Port for the API server")
@click.option("--host", "-h", default="127.0.0.1", help="Host for the API server")
def serve(port, host):
    """Start the Verdict API server for the dashboard."""
    import uvicorn
    console.print(f"\n[bold]Verdict API[/bold] → http://{host}:{port}")
    console.print("[dim]Dashboard:  http://localhost:5174[/dim]\n")
    uvicorn.run("api:app", host=host, port=port, reload=True)


# ── helpers ───────────────────────────────────────────────────────────────────

def _print_run_summary(summary, results):
    """Print a rich formatted run summary table."""
    console.print()

    t = Table(title=f"Results — {summary.suite} → {summary.target}", box=box.SIMPLE_HEAD)
    t.add_column("Test case",   style="dim", no_wrap=True)
    t.add_column("Score",       justify="right")
    t.add_column("Pass",        justify="center")
    t.add_column("Evaluators",  style="dim")
    t.add_column("Error",       style="red dim")

    for r in results:
        score_color = "green" if r.final_score >= 0.8 else "yellow" if r.final_score >= 0.6 else "red"
        passed_icon = "[green]✓[/green]" if r.passed else "[red]✗[/red]"
        evals = ", ".join(f"{e.evaluator}:{e.score:.2f}" for e in r.eval_results)
        t.add_row(
            r.test_case_id,
            f"[{score_color}]{r.final_score:.3f}[/{score_color}]",
            passed_icon,
            evals,
            (r.error or "")[:40],
        )

    console.print(t)

    score_color = "green" if summary.mean_score >= 0.8 else "yellow" if summary.mean_score >= 0.6 else "red"
    console.print(
        f"  Mean score: [{score_color}]{summary.mean_score:.3f}[/{score_color}]  "
        f"Pass rate: {summary.pass_rate:.0%} ({summary.passed_cases}/{summary.total_cases})  "
        f"Run: [dim]{summary.run_id}[/dim]"
    )


# ── entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    cli()