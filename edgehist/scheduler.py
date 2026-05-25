from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .db import default_db_path

DEFAULT_TASK_NAME = "EdgeHistoryArchive"


def build_install_command(time: str = "02:00", task_name: str = DEFAULT_TASK_NAME, db_path: Path | None = None) -> list[str]:
    archive_db = str(db_path or default_db_path())
    task_run = f'"{sys.executable}" -m edgehist ingest --db "{archive_db}"'
    return [
        "schtasks",
        "/Create",
        "/SC",
        "DAILY",
        "/TN",
        task_name,
        "/TR",
        task_run,
        "/ST",
        time,
        "/F",
    ]


def install(time: str = "02:00", task_name: str = DEFAULT_TASK_NAME, db_path: Path | None = None, *, dry_run: bool = False) -> subprocess.CompletedProcess | list[str]:
    cmd = build_install_command(time, task_name, db_path)
    if dry_run:
        return cmd
    return subprocess.run(cmd, check=False, capture_output=True, text=True)


def status(task_name: str = DEFAULT_TASK_NAME) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks", "/Query", "/TN", task_name, "/FO", "LIST", "/V"],
        check=False,
        capture_output=True,
        text=True,
    )


def remove(task_name: str = DEFAULT_TASK_NAME) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["schtasks", "/Delete", "/TN", task_name, "/F"],
        check=False,
        capture_output=True,
        text=True,
    )

