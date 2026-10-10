from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Optional

import typer
from rich import box
from rich.console import Console
from rich.progress import BarColumn, Progress, TaskProgressColumn, TextColumn, TimeElapsedColumn
from rich.table import Table

from . import __version__
from .db import default_db_path
from .ingest import ingest_history
from .scheduler import DEFAULT_TASK_NAME
from . import scheduler as scheduler_mod
from .search import (
    Record,
    domain_records,
    download_records,
    get_open_target,
    recent_records,
    search_records,
    stats as archive_stats,
)
from .timeconv import iso_utc_to_local_display
from .web import serve as serve_web

app = typer.Typer(help="Persist and search Microsoft Edge browsing history.")
schedule_app = typer.Typer(help="Manage the Windows scheduled import task.")
app.add_typer(schedule_app, name="schedule")
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"edgehist {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool = typer.Option(False, "--version", callback=_version_callback, is_eager=True, help="Show version."),
) -> None:
    pass


@app.command()
def ingest(
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    user_data_dir: Optional[Path] = typer.Option(None, "--user-data-dir", help="Edge User Data directory."),
    history_copy: Optional[Path] = typer.Option(None, "--history-copy", help="Read a specific copied History SQLite file."),
    profile_name: str = typer.Option("Manual", "--profile-name", help="Profile name for --history-copy imports."),
    snapshot_timeout: float = typer.Option(60.0, "--snapshot-timeout", min=1.0, help="Seconds to wait for a locked Edge history snapshot before failing."),
    no_progress: bool = typer.Option(False, "--no-progress", help="Disable the live import progress display."),
) -> None:
    """Import Edge history into the local archive."""
    progress_callback = None
    if no_progress:
        result = ingest_history(
            db_path=db,
            user_data_dir=user_data_dir,
            history_copy=history_copy,
            profile_name=profile_name,
            snapshot_timeout=snapshot_timeout,
        )
    else:
        task_ids: dict[tuple[str, str], int] = {}
        with Progress(
            TextColumn("[bold cyan]{task.fields[profile]}", justify="right"),
            TextColumn("{task.fields[stage]}", justify="left"),
            BarColumn(),
            TaskProgressColumn(),
            TimeElapsedColumn(),
            console=console,
        ) as live_progress:
            def progress_callback(profile: str, stage: str, completed: int, total: int) -> None:
                key = (profile, stage)
                safe_total = max(total, 1)
                safe_completed = safe_total if total == 0 else min(completed, safe_total)
                task_id = task_ids.get(key)
                if task_id is None:
                    task_ids[key] = live_progress.add_task(
                        "",
                        total=safe_total,
                        completed=safe_completed,
                        profile=profile,
                        stage=stage,
                    )
                    return
                live_progress.update(task_id, total=safe_total, completed=safe_completed)

            result = ingest_history(
                db_path=db,
                user_data_dir=user_data_dir,
                history_copy=history_copy,
                profile_name=profile_name,
                snapshot_timeout=snapshot_timeout,
                progress=progress_callback,
            )
    if not result.profiles:
        console.print("[yellow]No Edge history profiles found.[/yellow]")
        raise typer.Exit(1)

    table = Table(title="Import result", box=box.ASCII)
    table.add_column("Profile")
    table.add_column("Pages", justify="right")
    table.add_column("Visits", justify="right")
    table.add_column("Search terms", justify="right")
    table.add_column("Downloads", justify="right")
    table.add_column("Error")
    for item in result.profiles:
        table.add_row(
            item.profile,
            str(item.pages_new),
            str(item.visits_new),
            str(item.search_terms_new),
            str(item.downloads_new),
            item.error or "",
        )
    console.print(table)
    console.print(f"Database: {db or default_db_path()}")
    if any(item.error for item in result.profiles):
        raise typer.Exit(2)


@app.command()
def web(
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address; localhost is safest."),
    port: int = typer.Option(8765, "--port", min=1, max=65535, help="HTTP port."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Do not open the browser automatically."),
) -> None:
    """Open the local browser UI for viewing and searching the archive."""
    serve_web(db_path=db, host=host, port=port, open_browser=not no_browser)


@app.command("search")
def search_command(
    query: str = typer.Argument(..., help="Search text."),
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    record_type: str = typer.Option("all", "--type", help="history, search, download, or all."),
    since: Optional[str] = typer.Option(None, "--since", help="Local date YYYY-MM-DD."),
    until: Optional[str] = typer.Option(None, "--until", help="Local date YYYY-MM-DD."),
    domain: Optional[str] = typer.Option(None, "--domain", help="Restrict to a domain."),
    limit: int = typer.Option(20, "--limit", min=1, max=500, help="Maximum results."),
) -> None:
    """Search titles, URLs, search terms, and download paths."""
    _validate_type(record_type)
    records = search_records(
        query,
        db_path=db,
        record_type=record_type,
        since=since,
        until=until,
        domain=domain,
        limit=limit,
    )
    _print_records(records, title=f"Search: {query}")


@app.command()
def recent(
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    days: int = typer.Option(7, "--days", min=1, help="Look back this many days."),
    limit: int = typer.Option(20, "--limit", min=1, max=500, help="Maximum results."),
) -> None:
    """Show recent archived visits."""
    _print_records(recent_records(db_path=db, days=days, limit=limit), title=f"Recent visits: {days} days")


@app.command()
def domain(
    domain: str = typer.Argument(..., help="Domain to inspect, such as github.com."),
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum results."),
) -> None:
    """Show archived visits for a domain."""
    _print_records(domain_records(domain, db_path=db, limit=limit), title=f"Domain: {domain}")


@app.command()
def downloads(
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="Maximum results."),
) -> None:
    """Show archived downloads."""
    _print_records(download_records(db_path=db, limit=limit), title="Downloads")


@app.command()
def stats(
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
) -> None:
    """Show archive statistics."""
    data = archive_stats(db_path=db)
    table = Table(title="Archive stats", box=box.ASCII)
    table.add_column("Metric")
    table.add_column("Value", overflow="fold")
    for key, value in data.items():
        table.add_row(key, "" if value is None else str(value))
    console.print(table)


@app.command("open")
def open_command(
    record_id: str = typer.Argument(..., help="Record id from CLI output, such as H12 or D3."),
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
) -> None:
    """Open a URL or reveal a downloaded file."""
    target = get_open_target(record_id, db_path=db)
    if not target:
        console.print(f"[red]Record not found:[/red] {record_id}")
        raise typer.Exit(1)
    target_type, value = target
    if target_type == "url":
        os.startfile(value)  # type: ignore[attr-defined]
        console.print(value)
        return
    path = Path(value)
    if path.exists():
        subprocess.run(["explorer.exe", f"/select,{path}"], check=False)
        console.print(str(path))
    elif path.parent.exists():
        subprocess.run(["explorer.exe", str(path.parent)], check=False)
        console.print(str(path.parent))
    else:
        console.print(f"[yellow]Download path no longer exists:[/yellow] {value}")
        raise typer.Exit(1)


@schedule_app.command("install")
def schedule_install(
    time: str = typer.Option("02:00", "--time", help="Daily run time in HH:MM."),
    db: Optional[Path] = typer.Option(None, "--db", help="Archive database path."),
    task_name: str = typer.Option(DEFAULT_TASK_NAME, "--task-name", help="Windows task name."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the schtasks command without running it."),
) -> None:
    """Install a daily Windows scheduled import task."""
    result = scheduler_mod.install(time=time, task_name=task_name, db_path=db, dry_run=dry_run)
    if dry_run:
        console.print(subprocess.list2cmdline([str(part) for part in result]), soft_wrap=True)
        return
    _print_process_result(result)


@schedule_app.command("status")
def schedule_status(
    task_name: str = typer.Option(DEFAULT_TASK_NAME, "--task-name", help="Windows task name."),
) -> None:
    """Show the scheduled task status."""
    _print_process_result(scheduler_mod.status(task_name=task_name))


@schedule_app.command("remove")
def schedule_remove(
    task_name: str = typer.Option(DEFAULT_TASK_NAME, "--task-name", help="Windows task name."),
) -> None:
    """Remove the scheduled import task."""
    _print_process_result(scheduler_mod.remove(task_name=task_name))


def _validate_type(record_type: str) -> None:
    if record_type not in {"history", "search", "download", "all"}:
        console.print("[red]--type must be one of history, search, download, all[/red]")
        raise typer.Exit(1)


def _print_records(records: list[Record], *, title: str) -> None:
    table = Table(title=title, box=box.ASCII)
    table.add_column("ID", no_wrap=True)
    table.add_column("Time", no_wrap=True)
    table.add_column("Type", no_wrap=True)
    table.add_column("Title / File")
    table.add_column("Domain")
    table.add_column("URL / Path", overflow="fold")
    for record in records:
        table.add_row(
            record.id,
            iso_utc_to_local_display(record.time_utc),
            record.kind,
            _truncate(record.title, 50),
            record.domain,
            _truncate(record.target, 90),
        )
    console.print(table)
    if not records:
        console.print("[yellow]No records found.[/yellow]")


def _truncate(value: str, length: int) -> str:
    value = value or ""
    if len(value) <= length:
        return value
    return value[: length - 3] + "..."


def _print_process_result(result: subprocess.CompletedProcess) -> None:
    if result.stdout:
        console.print(result.stdout.strip())
    if result.stderr:
        console.print(f"[red]{result.stderr.strip()}[/red]")
    if result.returncode != 0:
        raise typer.Exit(result.returncode)
