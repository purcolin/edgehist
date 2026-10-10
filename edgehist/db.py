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
    con.execute("PRAGMA busy_timeout = 10000")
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
            source_key TEXT,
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
    # Lightweight, idempotent migrations for databases created by 0.1.x.
    visit_sql = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='visits'").fetchone()[0] or ""
    if "UNIQUE(profile, url, visit_time_raw, transition)" in visit_sql:
        con.execute("ALTER TABLE visits RENAME TO visits_legacy")
        con.execute("DROP INDEX IF EXISTS idx_visits_time")
        con.execute("DROP INDEX IF EXISTS idx_visits_domain")
        con.execute(
            """
            CREATE TABLE visits (
                id INTEGER PRIMARY KEY, profile TEXT NOT NULL, edge_visit_id INTEGER, page_id INTEGER,
                url TEXT NOT NULL, title TEXT, domain TEXT, visit_time_raw INTEGER NOT NULL,
                visit_time_utc TEXT, transition INTEGER, from_visit INTEGER, external_referrer_url TEXT,
                visit_duration INTEGER, FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE SET NULL
            )
            """
        )
        con.execute(
            """INSERT INTO visits SELECT id, profile, edge_visit_id, page_id, url, title, domain,
               visit_time_raw, visit_time_utc, transition, from_visit, external_referrer_url, visit_duration
               FROM visits_legacy"""
        )
        con.execute("DROP TABLE visits_legacy")
    con.execute("CREATE INDEX IF NOT EXISTS idx_visits_time ON visits(visit_time_utc DESC)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_visits_domain ON visits(domain)")
    columns = {row["name"] for row in con.execute("PRAGMA table_info(search_terms)")}
    if "source_key" not in columns:
        con.execute("ALTER TABLE search_terms RENAME TO search_terms_legacy")
        con.execute(
            """
            CREATE TABLE search_terms (
                id INTEGER PRIMARY KEY, profile TEXT NOT NULL, keyword_id INTEGER, page_id INTEGER,
                term TEXT NOT NULL, normalized_term TEXT NOT NULL, url TEXT, title TEXT, domain TEXT,
                source_key TEXT NOT NULL, FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE SET NULL
            )
            """
        )
        con.execute(
            """
            INSERT INTO search_terms(id, profile, keyword_id, page_id, term, normalized_term, url, title, domain, source_key)
            SELECT id, profile, keyword_id, page_id, term, normalized_term, url, title, domain,
                   profile || '|' || COALESCE(keyword_id, '') || '|' || COALESCE(url, '') || '|' || term
            FROM search_terms_legacy
            """
        )
        con.execute("DROP TABLE search_terms_legacy")
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_visits_edge_id ON visits(profile, edge_visit_id)"
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_search_source_key ON search_terms(profile, source_key)"
    )
    con.commit()


def upsert_profile(con: sqlite3.Connection, name: str, history_path: str | None = None) -> None:
    con.execute(
        """
        INSERT INTO profiles(name, history_path)
        VALUES(?, ?)
        ON CONFLICT(name) DO UPDATE SET history_path=COALESCE(excluded.history_path, profiles.history_path)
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
        existing_row = con.execute("SELECT * FROM pages WHERE id=?", (page_id,)).fetchone()
        incoming_last = page["last_visit_time_raw"]
        existing_last = existing_row["last_visit_time_raw"] if existing_row else None
        use_incoming_last = incoming_last is not None and (existing_last is None or incoming_last >= existing_last)
        effective_title = page["title"] or (existing_row["title"] if existing_row else "")
        effective_domain = page["domain"] or (existing_row["domain"] if existing_row else "")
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
                effective_title,
                effective_domain,
                max(page["visit_count"] or 0, existing_row["visit_count"] or 0) if existing_row else page["visit_count"],
                max(page["typed_count"] or 0, existing_row["typed_count"] or 0) if existing_row else page["typed_count"],
                page["hidden"],
                page["last_visit_time_raw"] if use_incoming_last else existing_last,
                page["last_visit_time_utc"] if use_incoming_last else (existing_row["last_visit_time_utc"] if existing_row else None),
                page_id,
            ),
        )
        _replace_fts(con, "history", page_id, effective_title, page["url"], effective_domain, "")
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
    url = page["url"] if page else visit.get("url", "")
    if not url or visit["visit_time_raw"] is None:
        return False
    if visit["edge_visit_id"] is not None:
        existing = con.execute(
            "SELECT id FROM visits WHERE profile=? AND edge_visit_id=?",
            (profile, visit["edge_visit_id"]),
        ).fetchone()
        if existing:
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
            page["title"] if page else visit.get("title", ""),
            page["domain"] if page else visit.get("domain", ""),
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
    source_key = "|".join(
        str(value or "") for value in [term["keyword_id"], term["edge_url_id"], term["term"], term["normalized_term"]]
    )
    existing = con.execute(
        "SELECT id FROM search_terms WHERE profile=? AND source_key=?",
        (profile, source_key),
    ).fetchone()
    if existing:
        _replace_fts(con, "search", int(existing["id"]), term["term"], term["url"], term["domain"], term["title"])
        return False
    cur = con.execute(
        """
        INSERT OR IGNORE INTO search_terms(
            profile, keyword_id, page_id, term, normalized_term, url, title, domain, source_key
        )
        VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            source_key,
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
    existing = con.execute(
        "SELECT id FROM downloads WHERE profile=? AND dedupe_key=?",
        (profile, dedupe_key),
    ).fetchone()
    if existing:
        con.execute(
            """
            UPDATE downloads SET edge_download_id=?, guid=?, current_path=?, target_path=?, filename=?,
                source_url=?, referrer=?, site_url=?, tab_url=?, tab_referrer_url=?, domain=?,
                start_time_raw=?, start_time_utc=?, end_time_raw=?, end_time_utc=?, received_bytes=?,
                total_bytes=?, state=?, danger_type=?, mime_type=?, original_mime_type=?
            WHERE id=?
            """,
            (
                download["edge_download_id"], download["guid"], download["current_path"], download["target_path"],
                download["filename"], download["source_url"], download["referrer"], download["site_url"],
                download["tab_url"], download["tab_referrer_url"], download["domain"], download["start_time_raw"],
                download["start_time_utc"], download["end_time_raw"], download["end_time_utc"], download["received_bytes"],
                download["total_bytes"], download["state"], download["danger_type"], download["mime_type"],
                download["original_mime_type"], int(existing["id"]),
            ),
        )
        _replace_fts(con, "download", int(existing["id"]), download["filename"], download["target_path"], download["domain"], download["source_url"])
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
