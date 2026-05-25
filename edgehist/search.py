from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import db
from .timeconv import parse_local_date_to_utc_iso
from .urlutil import domain_matches


@dataclass
class Record:
    id: str
    kind: str
    time_utc: str | None
    title: str
    domain: str
    target: str
    extra: str = ""


def search_records(
    query: str,
    *,
    db_path: Path | None = None,
    record_type: str = "all",
    since: str | None = None,
    until: str | None = None,
    domain: str | None = None,
    limit: int = 20,
) -> list[Record]:
    since_iso = parse_local_date_to_utc_iso(since)
    until_iso = parse_local_date_to_utc_iso(until, end_of_day=True)
    fts_query = build_fts_query(query)
    with db.connect(db_path) as con:
        db.init_db(con)
        rows = con.execute(
            """
            SELECT kind, ref_id
            FROM archive_fts
            WHERE archive_fts MATCH ?
            LIMIT ?
            """,
            (fts_query, max(limit * 5, limit)),
        ).fetchall()
        records = []
        for row in rows:
            if record_type != "all" and row["kind"] != record_type:
                continue
            record = _record_for_fts_row(con, row["kind"], row["ref_id"])
            if not record:
                continue
            if not _passes_filters(record, since_iso, until_iso, domain):
                continue
            records.append(record)
            if len(records) >= limit:
                break
        return records


def recent_records(
    *,
    db_path: Path | None = None,
    days: int = 7,
    limit: int = 20,
) -> list[Record]:
    with db.connect(db_path) as con:
        db.init_db(con)
        rows = con.execute(
            """
            SELECT id, visit_time_utc, title, domain, url
            FROM visits
            WHERE visit_time_utc >= datetime('now', ?)
            ORDER BY visit_time_utc DESC
            LIMIT ?
            """,
            (f"-{days} days", limit),
        ).fetchall()
        return [
            Record(f"H{row['id']}", "history", row["visit_time_utc"], row["title"] or "", row["domain"] or "", row["url"])
            for row in rows
        ]


def domain_records(
    domain: str,
    *,
    db_path: Path | None = None,
    limit: int = 50,
) -> list[Record]:
    normalized = domain.lower().lstrip(".")
    with db.connect(db_path) as con:
        db.init_db(con)
        rows = con.execute(
            """
            SELECT id, visit_time_utc, title, domain, url
            FROM visits
            WHERE domain = ? OR domain LIKE ?
            ORDER BY visit_time_utc DESC
            LIMIT ?
            """,
            (normalized, f"%.{normalized}", limit),
        ).fetchall()
        return [
            Record(f"H{row['id']}", "history", row["visit_time_utc"], row["title"] or "", row["domain"] or "", row["url"])
            for row in rows
        ]


def download_records(
    *,
    db_path: Path | None = None,
    limit: int = 50,
) -> list[Record]:
    with db.connect(db_path) as con:
        db.init_db(con)
        rows = con.execute(
            """
            SELECT id, start_time_utc, filename, domain, target_path, source_url, total_bytes
            FROM downloads
            ORDER BY start_time_utc DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [
            Record(
                f"D{row['id']}",
                "download",
                row["start_time_utc"],
                row["filename"] or "",
                row["domain"] or "",
                row["target_path"] or "",
                row["source_url"] or "",
            )
            for row in rows
        ]


def stats(db_path: Path | None = None) -> dict[str, object]:
    with db.connect(db_path) as con:
        db.init_db(con)
        return {
            "db_path": str(db_path or db.default_db_path()),
            "profiles": con.execute("SELECT COUNT(*) FROM profiles").fetchone()[0],
            "pages": con.execute("SELECT COUNT(*) FROM pages").fetchone()[0],
            "visits": con.execute("SELECT COUNT(*) FROM visits").fetchone()[0],
            "search_terms": con.execute("SELECT COUNT(*) FROM search_terms").fetchone()[0],
            "downloads": con.execute("SELECT COUNT(*) FROM downloads").fetchone()[0],
            "visit_min": con.execute("SELECT MIN(visit_time_utc) FROM visits").fetchone()[0],
            "visit_max": con.execute("SELECT MAX(visit_time_utc) FROM visits").fetchone()[0],
            "last_import": con.execute("SELECT MAX(imported_at) FROM imports").fetchone()[0],
        }


def get_open_target(record_id: str, db_path: Path | None = None) -> tuple[str, str] | None:
    kind, numeric_id = parse_record_id(record_id)
    with db.connect(db_path) as con:
        db.init_db(con)
        if kind in ("history", None):
            row = con.execute("SELECT url FROM pages WHERE id=?", (numeric_id,)).fetchone()
            if row:
                return ("url", row["url"])
            row = con.execute("SELECT url FROM visits WHERE id=?", (numeric_id,)).fetchone()
            if row:
                return ("url", row["url"])
        if kind in ("download", None):
            row = con.execute("SELECT target_path, current_path FROM downloads WHERE id=?", (numeric_id,)).fetchone()
            if row:
                return ("download", row["target_path"] or row["current_path"])
        if kind in ("search", None):
            row = con.execute("SELECT url FROM search_terms WHERE id=?", (numeric_id,)).fetchone()
            if row and row["url"]:
                return ("url", row["url"])
    return None


def build_fts_query(query: str) -> str:
    terms = [part.strip() for part in query.split() if part.strip()]
    if not terms:
        return '""'
    return " ".join('"' + term.replace('"', '""') + '"' for term in terms)


def parse_record_id(record_id: str) -> tuple[str | None, int]:
    value = record_id.strip()
    if not value:
        raise ValueError("empty record id")
    prefix = value[0].upper()
    if prefix in {"H", "D", "S"}:
        kind = {"H": "history", "D": "download", "S": "search"}[prefix]
        value = value[1:]
    else:
        kind = None
    return kind, int(value)


def _record_for_fts_row(con: sqlite3.Connection, kind: str, ref_id: str) -> Record | None:
    if kind == "history":
        row = con.execute(
            "SELECT id, last_seen_utc, title, domain, url FROM pages WHERE id=?",
            (ref_id,),
        ).fetchone()
        if not row:
            return None
        return Record(f"H{row['id']}", "history", row["last_seen_utc"], row["title"] or "", row["domain"] or "", row["url"])
    if kind == "search":
        row = con.execute(
            """
            SELECT s.id, COALESCE(p.last_seen_utc, p.last_visit_time_utc) AS time_utc,
                   s.term, s.domain, s.url, s.title
            FROM search_terms s
            LEFT JOIN pages p ON p.id = s.page_id
            WHERE s.id=?
            """,
            (ref_id,),
        ).fetchone()
        if not row:
            return None
        return Record(f"S{row['id']}", "search", row["time_utc"], row["term"] or "", row["domain"] or "", row["url"] or "", row["title"] or "")
    if kind == "download":
        row = con.execute(
            "SELECT id, start_time_utc, filename, domain, target_path, source_url FROM downloads WHERE id=?",
            (ref_id,),
        ).fetchone()
        if not row:
            return None
        return Record(f"D{row['id']}", "download", row["start_time_utc"], row["filename"] or "", row["domain"] or "", row["target_path"] or "", row["source_url"] or "")
    return None


def _passes_filters(record: Record, since_iso: str | None, until_iso: str | None, domain: str | None) -> bool:
    if domain and not domain_matches(record.domain, domain):
        return False
    if since_iso and (not record.time_utc or record.time_utc < since_iso):
        return False
    if until_iso and (not record.time_utc or record.time_utc > until_iso):
        return False
    return True

