from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any


class ArchiveConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        super().__exit__(exc_type, exc_value, traceback)
        self.close()
        return False


def default_db_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
    return base / "EdgeHistoryArchive" / "edge_archive.db"


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, factory=ArchiveConnection)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


def init_db(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS profiles (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            history_path TEXT,
            last_imported_at TEXT
        );

        CREATE TABLE IF NOT EXISTS pages (
            id INTEGER PRIMARY KEY,
            profile TEXT NOT NULL,
            edge_url_id INTEGER,
            url TEXT NOT NULL,
            normalized_url TEXT NOT NULL,
            title TEXT,
            domain TEXT,
            visit_count INTEGER,
            typed_count INTEGER,
            hidden INTEGER,
            last_visit_time_raw INTEGER,
            last_visit_time_utc TEXT,
            first_visit_time_utc TEXT,
            last_seen_utc TEXT,
            UNIQUE(profile, normalized_url)
        );

        CREATE TABLE IF NOT EXISTS visits (
            id INTEGER PRIMARY KEY,
            profile TEXT NOT NULL,
            edge_visit_id INTEGER,
            page_id INTEGER,
            url TEXT NOT NULL,
            title TEXT,
            domain TEXT,
            visit_time_raw INTEGER NOT NULL,
            visit_time_utc TEXT,
            transition INTEGER,
            from_visit INTEGER,
            external_referrer_url TEXT,
            visit_duration INTEGER,
            UNIQUE(profile, url, visit_time_raw, transition),
            FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS search_terms (
            id INTEGER PRIMARY KEY,
            profile TEXT NOT NULL,
            keyword_id INTEGER,
            page_id INTEGER,
            term TEXT NOT NULL,
            normalized_term TEXT NOT NULL,
            url TEXT,
            title TEXT,
            domain TEXT,
            UNIQUE(profile, normalized_term, url),
            FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE SET NULL
        );

        CREATE TABLE IF NOT EXISTS downloads (
            id INTEGER PRIMARY KEY,
            profile TEXT NOT NULL,
            edge_download_id INTEGER,
            guid TEXT,
            dedupe_key TEXT NOT NULL,
            current_path TEXT,
            target_path TEXT,
            filename TEXT,
            source_url TEXT,
            referrer TEXT,
            site_url TEXT,
            tab_url TEXT,
            tab_referrer_url TEXT,
            domain TEXT,
            start_time_raw INTEGER,
            start_time_utc TEXT,
            end_time_raw INTEGER,
            end_time_utc TEXT,
            received_bytes INTEGER,
            total_bytes INTEGER,
            state INTEGER,
            danger_type INTEGER,
            mime_type TEXT,
            original_mime_type TEXT,
            UNIQUE(profile, dedupe_key)
        );

        CREATE TABLE IF NOT EXISTS imports (
            id INTEGER PRIMARY KEY,
            profile TEXT NOT NULL,
            source_path TEXT,
            imported_at TEXT NOT NULL,
            pages_new INTEGER NOT NULL,
            visits_new INTEGER NOT NULL,
            search_terms_new INTEGER NOT NULL,
            downloads_new INTEGER NOT NULL,
            error TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_visits_time ON visits(visit_time_utc DESC);
        CREATE INDEX IF NOT EXISTS idx_visits_domain ON visits(domain);
        CREATE INDEX IF NOT EXISTS idx_pages_domain ON pages(domain);
        CREATE INDEX IF NOT EXISTS idx_downloads_time ON downloads(start_time_utc DESC);
        CREATE INDEX IF NOT EXISTS idx_downloads_domain ON downloads(domain);
        """
    )
    con.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS archive_fts
        USING fts5(kind UNINDEXED, ref_id UNINDEXED, title, url, domain, extra, tokenize='unicode61')
        """
    )
    con.commit()


def upsert_profile(con: sqlite3.Connection, name: str, history_path: str | None = None) -> None:
    con.execute(
        """
        INSERT INTO profiles(name, history_path)
        VALUES(?, ?)
        ON CONFLICT(name) DO UPDATE SET history_path=excluded.history_path
        """,
        (name, history_path),
    )


def upsert_page(con: sqlite3.Connection, profile: str, page: dict[str, Any]) -> tuple[int, bool]:
    existing = con.execute(
        "SELECT id FROM pages WHERE profile=? AND normalized_url=?",
        (profile, page["normalized_url"]),
    ).fetchone()
    if existing:
        page_id = int(existing["id"])
        con.execute(
            """
            UPDATE pages
            SET edge_url_id=?, url=?, title=?, domain=?, visit_count=?, typed_count=?, hidden=?,
                last_visit_time_raw=?, last_visit_time_utc=?
            WHERE id=?
            """,
            (
                page["edge_url_id"],
                page["url"],
                page["title"],
                page["domain"],
                page["visit_count"],
                page["typed_count"],
                page["hidden"],
                page["last_visit_time_raw"],
                page["last_visit_time_utc"],
                page_id,
            ),
        )
        _replace_fts(con, "history", page_id, page["title"], page["url"], page["domain"], "")
        return page_id, False
    cur = con.execute(
        """
        INSERT INTO pages(
            profile, edge_url_id, url, normalized_url, title, domain, visit_count, typed_count,
            hidden, last_visit_time_raw, last_visit_time_utc, last_seen_utc
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile,
            page["edge_url_id"],
            page["url"],
            page["normalized_url"],
            page["title"],
            page["domain"],
            page["visit_count"],
            page["typed_count"],
            page["hidden"],
            page["last_visit_time_raw"],
            page["last_visit_time_utc"],
            page["last_visit_time_utc"],
        ),
    )
    page_id = int(cur.lastrowid)
    _replace_fts(con, "history", page_id, page["title"], page["url"], page["domain"], "")
    return page_id, True


def insert_visit(con: sqlite3.Connection, profile: str, visit: dict[str, Any], page: dict[str, Any] | None, page_id: int | None) -> bool:
    url = page["url"] if page else ""
    if not url or visit["visit_time_raw"] is None:
        return False
    cur = con.execute(
        """
        INSERT OR IGNORE INTO visits(
            profile, edge_visit_id, page_id, url, title, domain, visit_time_raw, visit_time_utc,
            transition, from_visit, external_referrer_url, visit_duration
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile,
            visit["edge_visit_id"],
            page_id,
            url,
            page["title"] if page else "",
            page["domain"] if page else "",
            visit["visit_time_raw"],
            visit["visit_time_utc"],
            visit["transition"],
            visit["from_visit"],
            visit["external_referrer_url"],
            visit["visit_duration"],
        ),
    )
    return cur.rowcount > 0


def insert_search_term(con: sqlite3.Connection, profile: str, term: dict[str, Any], page_id: int | None) -> bool:
    if not term["term"]:
        return False
    cur = con.execute(
        """
        INSERT OR IGNORE INTO search_terms(
            profile, keyword_id, page_id, term, normalized_term, url, title, domain
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile,
            term["keyword_id"],
            page_id,
            term["term"],
            term["normalized_term"],
            term["url"],
            term["title"],
            term["domain"],
        ),
    )
    if cur.rowcount > 0:
        _replace_fts(
            con,
            "search",
            int(cur.lastrowid),
            term["term"],
            term["url"],
            term["domain"],
            term["title"],
        )
        return True
    row = con.execute(
        "SELECT id FROM search_terms WHERE profile=? AND normalized_term=? AND url=?",
        (profile, term["normalized_term"], term["url"]),
    ).fetchone()
    if row:
        _replace_fts(con, "search", int(row["id"]), term["term"], term["url"], term["domain"], term["title"])
    return False


def insert_download(con: sqlite3.Connection, profile: str, download: dict[str, Any]) -> bool:
    dedupe_key = download["guid"] or f"{download['target_path']}|{download['start_time_raw']}"
    if not dedupe_key.strip("|"):
        return False
    cur = con.execute(
        """
        INSERT OR IGNORE INTO downloads(
            profile, edge_download_id, guid, dedupe_key, current_path, target_path, filename,
            source_url, referrer, site_url, tab_url, tab_referrer_url, domain,
            start_time_raw, start_time_utc, end_time_raw, end_time_utc,
            received_bytes, total_bytes, state, danger_type, mime_type, original_mime_type
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile,
            download["edge_download_id"],
            download["guid"],
            dedupe_key,
            download["current_path"],
            download["target_path"],
            download["filename"],
            download["source_url"],
            download["referrer"],
            download["site_url"],
            download["tab_url"],
            download["tab_referrer_url"],
            download["domain"],
            download["start_time_raw"],
            download["start_time_utc"],
            download["end_time_raw"],
            download["end_time_utc"],
            download["received_bytes"],
            download["total_bytes"],
            download["state"],
            download["danger_type"],
            download["mime_type"],
            download["original_mime_type"],
        ),
    )
    if cur.rowcount > 0:
        _replace_fts(
            con,
            "download",
            int(cur.lastrowid),
            download["filename"],
            download["target_path"],
            download["domain"],
            " ".join(
                part
                for part in [download["source_url"], download["mime_type"], download["original_mime_type"]]
                if part
            ),
        )
        return True
    row = con.execute(
        "SELECT id FROM downloads WHERE profile=? AND dedupe_key=?",
        (profile, dedupe_key),
    ).fetchone()
    if row:
        _replace_fts(
            con,
            "download",
            int(row["id"]),
            download["filename"],
            download["target_path"],
            download["domain"],
            download["source_url"],
        )
    return False


def refresh_page_visit_bounds(con: sqlite3.Connection) -> None:
    con.execute(
        """
        UPDATE pages
        SET first_visit_time_utc = (
                SELECT MIN(v.visit_time_utc) FROM visits v WHERE v.page_id = pages.id
            ),
            last_seen_utc = COALESCE(
                (SELECT MAX(v.visit_time_utc) FROM visits v WHERE v.page_id = pages.id),
                pages.last_visit_time_utc
            )
        """
    )


def record_import(
    con: sqlite3.Connection,
    profile: str,
    source_path: str | None,
    imported_at: str,
    counts: dict[str, int],
    error: str | None = None,
) -> None:
    con.execute(
        """
        INSERT INTO imports(profile, source_path, imported_at, pages_new, visits_new, search_terms_new, downloads_new, error)
        VALUES(?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            profile,
            source_path,
            imported_at,
            counts.get("pages_new", 0),
            counts.get("visits_new", 0),
            counts.get("search_terms_new", 0),
            counts.get("downloads_new", 0),
            error,
        ),
    )
    con.execute("UPDATE profiles SET last_imported_at=? WHERE name=?", (imported_at, profile))


def _replace_fts(con: sqlite3.Connection, kind: str, ref_id: int, title: str, url: str, domain: str, extra: str) -> None:
    con.execute("DELETE FROM archive_fts WHERE kind=? AND ref_id=?", (kind, str(ref_id)))
    con.execute(
        "INSERT INTO archive_fts(kind, ref_id, title, url, domain, extra) VALUES(?, ?, ?, ?, ?, ?)",
        (kind, str(ref_id), title or "", url or "", domain or "", extra or ""),
    )
