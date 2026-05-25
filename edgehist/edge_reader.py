from __future__ import annotations

import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .timeconv import chromium_us_to_iso_utc
from .urlutil import domain_from_url, normalize_url


@dataclass(frozen=True)
class EdgeProfile:
    name: str
    history_path: Path


def default_user_data_dir() -> Path:
    import os

    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "Microsoft" / "Edge" / "User Data"


def discover_profiles(user_data_dir: Path | None = None) -> list[EdgeProfile]:
    root = user_data_dir or default_user_data_dir()
    if not root.exists():
        return []
    candidates = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        if child.name != "Default" and not child.name.startswith("Profile "):
            continue
        history = child / "History"
        if history.exists():
            candidates.append(EdgeProfile(child.name, history))
    return sorted(candidates, key=lambda profile: (profile.name != "Default", profile.name))


@contextmanager
def copied_history(path: Path) -> Iterator[Path]:
    tmp = Path(tempfile.gettempdir()) / f"edge_history_{next(tempfile._get_candidate_names())}.sqlite"
    shutil.copy2(path, tmp)
    try:
        yield tmp
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    return con


def table_exists(con: sqlite3.Connection, table: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    if not table_exists(con, table):
        return set()
    return {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}


def read_history_copy(path: Path) -> dict[str, list[dict]]:
    with closing(_connect(path)) as con:
        return {
            "pages": _read_pages(con),
            "visits": _read_visits(con),
            "search_terms": _read_search_terms(con),
            "downloads": _read_downloads(con),
        }


def _read_pages(con: sqlite3.Connection) -> list[dict]:
    if not table_exists(con, "urls"):
        return []
    rows = con.execute(
        """
        SELECT id, url, title, visit_count, typed_count, last_visit_time, hidden
        FROM urls
        """
    ).fetchall()
    pages = []
    for row in rows:
        url = row["url"] or ""
        pages.append(
            {
                "edge_url_id": row["id"],
                "url": url,
                "normalized_url": normalize_url(url),
                "title": row["title"] or "",
                "domain": domain_from_url(url),
                "visit_count": row["visit_count"] or 0,
                "typed_count": row["typed_count"] or 0,
                "last_visit_time_raw": row["last_visit_time"],
                "last_visit_time_utc": chromium_us_to_iso_utc(row["last_visit_time"]),
                "hidden": row["hidden"] or 0,
            }
        )
    return pages


def _read_visits(con: sqlite3.Connection) -> list[dict]:
    if not table_exists(con, "visits"):
        return []
    cols = table_columns(con, "visits")
    optional = [
        "from_visit",
        "external_referrer_url",
        "transition",
        "visit_duration",
    ]
    selected = ["id", "url", "visit_time"] + [col for col in optional if col in cols]
    rows = con.execute(f"SELECT {', '.join(selected)} FROM visits").fetchall()
    visits = []
    for row in rows:
        visits.append(
            {
                "edge_visit_id": row["id"],
                "edge_url_id": row["url"],
                "visit_time_raw": row["visit_time"],
                "visit_time_utc": chromium_us_to_iso_utc(row["visit_time"]),
                "from_visit": row["from_visit"] if "from_visit" in row.keys() else None,
                "external_referrer_url": row["external_referrer_url"]
                if "external_referrer_url" in row.keys()
                else None,
                "transition": row["transition"] if "transition" in row.keys() else 0,
                "visit_duration": row["visit_duration"] if "visit_duration" in row.keys() else None,
            }
        )
    return visits


def _read_search_terms(con: sqlite3.Connection) -> list[dict]:
    if not table_exists(con, "keyword_search_terms"):
        return []
    rows = con.execute(
        """
        SELECT k.keyword_id, k.url_id, k.term, k.normalized_term, u.url, u.title
        FROM keyword_search_terms k
        LEFT JOIN urls u ON u.id = k.url_id
        """
    ).fetchall()
    terms = []
    for row in rows:
        url = row["url"] or ""
        terms.append(
            {
                "keyword_id": row["keyword_id"],
                "edge_url_id": row["url_id"],
                "term": row["term"] or "",
                "normalized_term": row["normalized_term"] or (row["term"] or "").lower(),
                "url": url,
                "title": row["title"] or "",
                "domain": domain_from_url(url),
            }
        )
    return terms


def _read_downloads(con: sqlite3.Connection) -> list[dict]:
    if not table_exists(con, "downloads"):
        return []
    cols = table_columns(con, "downloads")
    wanted = [
        "id",
        "guid",
        "current_path",
        "target_path",
        "start_time",
        "received_bytes",
        "total_bytes",
        "state",
        "danger_type",
        "end_time",
        "referrer",
        "site_url",
        "tab_url",
        "tab_referrer_url",
        "mime_type",
        "original_mime_type",
    ]
    selected = [col for col in wanted if col in cols]
    if not selected:
        return []
    rows = con.execute(f"SELECT {', '.join(selected)} FROM downloads").fetchall()
    downloads = []
    for row in rows:
        get = lambda key, default=None: row[key] if key in row.keys() else default
        target_path = get("target_path") or get("current_path") or ""
        source_url = get("tab_url") or get("site_url") or get("referrer") or ""
        downloads.append(
            {
                "edge_download_id": get("id"),
                "guid": get("guid") or "",
                "current_path": get("current_path") or "",
                "target_path": target_path,
                "filename": Path(target_path).name if target_path else "",
                "source_url": source_url,
                "referrer": get("referrer") or "",
                "site_url": get("site_url") or "",
                "tab_url": get("tab_url") or "",
                "tab_referrer_url": get("tab_referrer_url") or "",
                "domain": domain_from_url(source_url),
                "start_time_raw": get("start_time"),
                "start_time_utc": chromium_us_to_iso_utc(get("start_time")),
                "end_time_raw": get("end_time"),
                "end_time_utc": chromium_us_to_iso_utc(get("end_time")),
                "received_bytes": get("received_bytes") or 0,
                "total_bytes": get("total_bytes") or 0,
                "state": get("state"),
                "danger_type": get("danger_type"),
                "mime_type": get("mime_type") or "",
                "original_mime_type": get("original_mime_type") or "",
            }
        )
    return downloads
