import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from typer.testing import CliRunner

from edgehist.cli import app
from edgehist.edge_reader import copied_history
from edgehist.ingest import ingest_history
from edgehist.search import download_records, search_records, stats
from edgehist.timeconv import datetime_to_chromium_us


class IngestSearchCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.history = self.root / "History"
        self.db_path = self.root / "archive.db"
        self._make_history_fixture(self.history)

    def tearDown(self):
        self.tmp.cleanup()

    def test_ingest_is_incremental_and_searchable(self):
        first = ingest_history(db_path=self.db_path, history_copy=self.history, profile_name="Default")
        second = ingest_history(db_path=self.db_path, history_copy=self.history, profile_name="Default")

        self.assertEqual(first.totals["pages_new"], 2)
        self.assertEqual(first.totals["visits_new"], 2)
        self.assertEqual(first.totals["search_terms_new"], 1)
        self.assertEqual(first.totals["downloads_new"], 1)
        self.assertEqual(second.totals["pages_new"], 0)
        self.assertEqual(second.totals["visits_new"], 0)
        self.assertEqual(second.totals["search_terms_new"], 0)
        self.assertEqual(second.totals["downloads_new"], 0)

        self.assertEqual(search_records("Example", db_path=self.db_path)[0].kind, "history")
        self.assertEqual(search_records("query", db_path=self.db_path, record_type="search")[0].kind, "search")
        self.assertEqual(download_records(db_path=self.db_path)[0].kind, "download")
        self.assertEqual(stats(db_path=self.db_path)["visits"], 2)

    def test_ingest_reports_staged_progress(self):
        events = []
        ingest_history(
            db_path=self.db_path,
            history_copy=self.history,
            profile_name="Default",
            progress=lambda *event: events.append(event),
        )

        self.assertIn(("Default", "snapshot", 1, 1), events)
        self.assertIn(("Default", "pages", 2, 2), events)
        self.assertIn(("Default", "visits", 2, 2), events)
        self.assertIn(("Default", "complete", 1, 1), events)

    def test_snapshot_reports_page_progress(self):
        events = []

        with copied_history(
            self.history,
            progress=lambda status, completed, total: events.append((status, completed, total)),
        ) as snapshot:
            self.assertTrue(snapshot.exists())

        self.assertTrue(events)
        final_status, final_completed, final_total = events[-1]
        self.assertEqual(final_completed, final_total)
        self.assertIn(final_status, {0, 101})

    def test_cli_commands(self):
        runner = CliRunner()
        result = runner.invoke(
            app,
            ["ingest", "--db", str(self.db_path), "--history-copy", str(self.history), "--profile-name", "Default"],
        )
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("snapshot", result.output)

        result = runner.invoke(app, ["search", "Example", "--db", str(self.db_path)])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("Example", result.output)

        result = runner.invoke(app, ["stats", "--db", str(self.db_path)])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("visits", result.output)

    def _make_history_fixture(self, path: Path):
        con = sqlite3.connect(path)
        con.executescript(
            """
            CREATE TABLE urls (
                id INTEGER PRIMARY KEY,
                url LONGVARCHAR,
                title LONGVARCHAR,
                visit_count INTEGER,
                typed_count INTEGER,
                last_visit_time INTEGER,
                hidden INTEGER
            );
            CREATE TABLE visits (
                id INTEGER PRIMARY KEY,
                url INTEGER,
                visit_time INTEGER,
                from_visit INTEGER,
                external_referrer_url TEXT,
                transition INTEGER,
                visit_duration INTEGER
            );
            CREATE TABLE keyword_search_terms (
                keyword_id INTEGER,
                url_id INTEGER,
                term LONGVARCHAR,
                normalized_term LONGVARCHAR
            );
            CREATE TABLE downloads (
                id INTEGER PRIMARY KEY,
                guid VARCHAR,
                current_path LONGVARCHAR,
                target_path LONGVARCHAR,
                start_time INTEGER,
                received_bytes INTEGER,
                total_bytes INTEGER,
                state INTEGER,
                danger_type INTEGER,
                end_time INTEGER,
                referrer VARCHAR,
                site_url VARCHAR,
                tab_url VARCHAR,
                tab_referrer_url VARCHAR,
                mime_type VARCHAR(255),
                original_mime_type VARCHAR(255)
            );
            """
        )
        t1 = datetime_to_chromium_us(datetime(2026, 5, 25, 1, 0, 0, tzinfo=timezone.utc))
        t2 = datetime_to_chromium_us(datetime(2026, 5, 25, 2, 0, 0, tzinfo=timezone.utc))
        con.execute("INSERT INTO urls VALUES(1, ?, ?, 1, 0, ?, 0)", ("https://example.com/page", "Example Page", t1))
        con.execute("INSERT INTO urls VALUES(2, ?, ?, 1, 0, ?, 0)", ("https://search.example.com/?q=query", "Search", t2))
        con.execute("INSERT INTO visits VALUES(1, 1, ?, 0, '', 805306368, 0)", (t1,))
        con.execute("INSERT INTO visits VALUES(2, 2, ?, 0, '', 805306368, 0)", (t2,))
        con.execute("INSERT INTO keyword_search_terms VALUES(1, 2, 'query text', 'query text')")
        con.execute(
            "INSERT INTO downloads VALUES(1, 'guid-1', ?, ?, ?, 100, 100, 1, 0, ?, '', 'https://example.com', 'https://example.com/page', '', 'application/pdf', 'application/pdf')",
            ("C:\\Temp\\file.pdf", "C:\\Temp\\file.pdf", t2, t2),
        )
        con.commit()
        con.close()


if __name__ == "__main__":
    unittest.main()
