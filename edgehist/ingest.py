from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import db
from .edge_reader import EdgeProfile, copied_history, discover_profiles, read_history_copy

ProgressCallback = Callable[[str, str, int, int], None]


@dataclass
class IngestProfileResult:
    profile: str
    source_path: str
    pages_new: int = 0
    visits_new: int = 0
    search_terms_new: int = 0
    downloads_new: int = 0
    error: str | None = None


@dataclass
class IngestResult:
    profiles: list[IngestProfileResult] = field(default_factory=list)

    @property
    def totals(self) -> dict[str, int]:
        return {
            "pages_new": sum(item.pages_new for item in self.profiles),
            "visits_new": sum(item.visits_new for item in self.profiles),
            "search_terms_new": sum(item.search_terms_new for item in self.profiles),
            "downloads_new": sum(item.downloads_new for item in self.profiles),
        }


def ingest_history(
    *,
    db_path: Path | None = None,
    user_data_dir: Path | None = None,
    history_copy: Path | None = None,
    profile_name: str = "Manual",
    snapshot_timeout: float = 60,
    progress: ProgressCallback | None = None,
) -> IngestResult:
    result = IngestResult()
    with db.connect(db_path) as con:
        db.init_db(con)
        # Serialize imports so two scheduled/manual runs cannot interleave writes.
        con.execute("BEGIN IMMEDIATE")
        if history_copy:
            _ingest_one(
                con,
                EdgeProfile(profile_name, history_copy),
                result,
                copy_first=False,
                snapshot_timeout=snapshot_timeout,
                progress=progress,
            )
        else:
            profiles = discover_profiles(user_data_dir)
            for profile in profiles:
                _ingest_one(
                    con,
                    profile,
                    result,
                    copy_first=True,
                    snapshot_timeout=snapshot_timeout,
                    progress=progress,
                )
        con.commit()
    return result


def _ingest_one(
    con,
    profile: EdgeProfile,
    result: IngestResult,
    *,
    copy_first: bool,
    snapshot_timeout: float,
    progress: ProgressCallback | None,
) -> None:
    imported_at = datetime.now(timezone.utc).isoformat()
    profile_result = IngestProfileResult(profile=profile.name, source_path=str(profile.history_path))
    result.profiles.append(profile_result)
    db.upsert_profile(con, profile.name, str(profile.history_path))
    savepoint = f"ingest_{len(result.profiles)}"
    con.execute(f"SAVEPOINT {savepoint}")
    try:
        _report_progress(progress, profile.name, "snapshot", 0, 1)
        if copy_first:
            def snapshot_progress(status: int, completed: int, total: int) -> None:
                waiting = status in {5, 6}
                stage = "snapshot (waiting for Edge lock)" if waiting else "snapshot (copying pages)"
                _report_progress(progress, profile.name, stage, completed, total)

            with copied_history(
                profile.history_path,
                timeout_seconds=snapshot_timeout,
                progress=snapshot_progress,
            ) as copied:
                raw = read_history_copy(copied)
        else:
            raw = read_history_copy(profile.history_path)
        _report_progress(progress, profile.name, "snapshot", 1, 1)

        page_id_by_edge_url_id: dict[int, int] = {}
        page_by_edge_url_id: dict[int, dict] = {}
        _import_records = (
            ("pages", raw["pages"]),
            ("visits", raw["visits"]),
            ("search terms", raw["search_terms"]),
            ("downloads", raw["downloads"]),
        )
        for label, records in _import_records:
            _report_progress(progress, profile.name, label, 0, len(records))

        for index, page in enumerate(raw["pages"], start=1):
            page_id, created = db.upsert_page(con, profile.name, page)
            page_id_by_edge_url_id[page["edge_url_id"]] = page_id
            page_by_edge_url_id[page["edge_url_id"]] = page
            if created:
                profile_result.pages_new += 1
            if _should_report(index, len(raw["pages"])):
                _report_progress(progress, profile.name, "pages", index, len(raw["pages"]))

        for index, visit in enumerate(raw["visits"], start=1):
            page = page_by_edge_url_id.get(visit["edge_url_id"])
            page_id = page_id_by_edge_url_id.get(visit["edge_url_id"])
            if db.insert_visit(con, profile.name, visit, page, page_id):
                profile_result.visits_new += 1
            if _should_report(index, len(raw["visits"])):
                _report_progress(progress, profile.name, "visits", index, len(raw["visits"]))

        for index, term in enumerate(raw["search_terms"], start=1):
            page_id = page_id_by_edge_url_id.get(term["edge_url_id"])
            if db.insert_search_term(con, profile.name, term, page_id):
                profile_result.search_terms_new += 1
            if _should_report(index, len(raw["search_terms"])):
                _report_progress(progress, profile.name, "search terms", index, len(raw["search_terms"]))

        for index, download in enumerate(raw["downloads"], start=1):
            if db.insert_download(con, profile.name, download):
                profile_result.downloads_new += 1
            if _should_report(index, len(raw["downloads"])):
                _report_progress(progress, profile.name, "downloads", index, len(raw["downloads"]))

        db.refresh_page_visit_bounds(con)
        db.record_import(
            con,
            profile.name,
            str(profile.history_path),
            imported_at,
            {
                "pages_new": profile_result.pages_new,
                "visits_new": profile_result.visits_new,
                "search_terms_new": profile_result.search_terms_new,
                "downloads_new": profile_result.downloads_new,
            },
        )
        con.execute(f"RELEASE SAVEPOINT {savepoint}")
        _report_progress(progress, profile.name, "complete", 1, 1)
    except Exception as exc:
        con.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
        con.execute(f"RELEASE SAVEPOINT {savepoint}")
        profile_result.error = f"{type(exc).__name__}: {exc}"
        db.record_import(
            con,
            profile.name,
            str(profile.history_path),
            imported_at,
            {},
            error=profile_result.error,
        )
        _report_progress(progress, profile.name, "failed", 1, 1)


def _report_progress(
    callback: ProgressCallback | None,
    profile: str,
    stage: str,
    completed: int,
    total: int,
) -> None:
    if callback:
        callback(profile, stage, completed, total)


def _should_report(completed: int, total: int) -> bool:
    return completed == total or completed % 100 == 0
