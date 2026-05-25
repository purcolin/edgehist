from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import db
from .edge_reader import EdgeProfile, copied_history, discover_profiles, read_history_copy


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
) -> IngestResult:
    result = IngestResult()
    with db.connect(db_path) as con:
        db.init_db(con)
        if history_copy:
            _ingest_one(con, EdgeProfile(profile_name, history_copy), result, copy_first=False)
        else:
            profiles = discover_profiles(user_data_dir)
            for profile in profiles:
                _ingest_one(con, profile, result, copy_first=True)
        con.commit()
    return result


def _ingest_one(con, profile: EdgeProfile, result: IngestResult, *, copy_first: bool) -> None:
    imported_at = datetime.now(timezone.utc).isoformat()
    profile_result = IngestProfileResult(profile=profile.name, source_path=str(profile.history_path))
    result.profiles.append(profile_result)
    db.upsert_profile(con, profile.name)
    try:
        if copy_first:
            with copied_history(profile.history_path) as copied:
                raw = read_history_copy(copied)
        else:
            raw = read_history_copy(profile.history_path)

        page_id_by_edge_url_id: dict[int, int] = {}
        page_by_edge_url_id: dict[int, dict] = {}
        for page in raw["pages"]:
            page_id, created = db.upsert_page(con, profile.name, page)
            page_id_by_edge_url_id[page["edge_url_id"]] = page_id
            page_by_edge_url_id[page["edge_url_id"]] = page
            if created:
                profile_result.pages_new += 1

        for visit in raw["visits"]:
            page = page_by_edge_url_id.get(visit["edge_url_id"])
            page_id = page_id_by_edge_url_id.get(visit["edge_url_id"])
            if db.insert_visit(con, profile.name, visit, page, page_id):
                profile_result.visits_new += 1

        for term in raw["search_terms"]:
            page_id = page_id_by_edge_url_id.get(term["edge_url_id"])
            if db.insert_search_term(con, profile.name, term, page_id):
                profile_result.search_terms_new += 1

        for download in raw["downloads"]:
            if db.insert_download(con, profile.name, download):
                profile_result.downloads_new += 1

        db.refresh_page_visit_bounds(con)
        db.record_import(
            con,
            profile.name,
            None,
            imported_at,
            {
                "pages_new": profile_result.pages_new,
                "visits_new": profile_result.visits_new,
                "search_terms_new": profile_result.search_terms_new,
                "downloads_new": profile_result.downloads_new,
            },
        )
    except Exception as exc:
        profile_result.error = f"{type(exc).__name__}: {exc}"
        db.record_import(
            con,
            profile.name,
            None,
            imported_at,
            {},
            error=profile_result.error,
        )
