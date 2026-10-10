# edgehist

## 如果不希望找不到半年前看过的某个页面，请尝试本地持久化存储你的浏览器历史记录

`edgehist` is a local-first command-line tool for archiving and searching Microsoft Edge browsing history on Windows.

Microsoft Edge may only keep a limited recent history window. `edgehist` copies Edge's active `History` SQLite database to a temporary location, imports the data into a separate archive database, and lets you search that archive later from the terminal.

The tool is designed to stay local:

- no server process
- no cloud sync
- no telemetry
- no writes to Edge's own `History` file
- source paths are stored for import auditability; keep the archive database private

## Features

- Incrementally archive Edge history from `Default` and `Profile *` profiles.
- Store browser visits, search terms, and download records.
- Search titles, URLs, domains, search terms, and download paths with SQLite FTS5.
- Filter by record type, date range, domain, and result limit.
- Open archived URLs or reveal downloaded files from result IDs.
- Open a local read-only web interface for browsing, searching, and opening archived records.
- Install, inspect, and remove a Windows scheduled task for periodic imports.
- Use a plain SQLite database that can be backed up with normal file-copy tools.

## Install

Requirements:

- Windows
- Python 3.11 or newer
- Microsoft Edge

Install from PyPI after the package is published:

```powershell
python -m pip install edgehist
```

Install from a local checkout for development:

```powershell
python -m pip install -e .
```

Check the CLI:

```powershell
edgehist --version
```

You can also run without installing the console entry point:

```powershell
python -m edgehist --version
```

## Quick Start

Import the currently available Edge history:

```powershell
edgehist ingest
```

`ingest` shows staged progress for the SQLite snapshot and for importing pages, visits, search terms, and downloads. If Edge temporarily keeps its history database locked, the snapshot stage will say that it is waiting for the Edge lock. By default, a snapshot that makes no progress for 60 seconds fails cleanly instead of hanging; adjust this with:

```powershell
edgehist ingest --snapshot-timeout 120
```

For logs or scheduled jobs, dynamic progress output can be disabled with `edgehist ingest --no-progress`.

Show archive statistics:

```powershell
edgehist stats
```

Search everything:

```powershell
edgehist search "keyword"
```

Search only history visits from a domain:

```powershell
edgehist search "docs" --type history --domain example.com --limit 30
```

Show recent visits:

```powershell
edgehist recent --days 7
```

Show downloads:

```powershell
edgehist downloads --limit 20
```

Open the local web interface:

```powershell
edgehist web
```

It binds to `127.0.0.1:8765` by default. Use `--db`, `--port`, or `--no-browser` to customize it.

Open a result from CLI output:

```powershell
edgehist open H12
edgehist open D3
```

Result ID prefixes:

- `H`: history page or visit
- `S`: search term
- `D`: download record

## Commands

| Command | Purpose |
| --- | --- |
| `edgehist ingest` | Import Edge history into the archive database. |
| `edgehist search <query>` | Full-text search across history, search terms, and downloads. |
| `edgehist recent` | Show recent archived visits. |
| `edgehist domain <domain>` | Show archived visits for a domain. |
| `edgehist downloads` | Show archived download records. |
| `edgehist stats` | Show archive counts and time range. |
| `edgehist open <id>` | Open a URL or reveal a downloaded file. |
| `edgehist schedule install` | Create a daily Windows scheduled import task. |
| `edgehist schedule status` | Show the scheduled task status. |
| `edgehist schedule remove` | Delete the scheduled task. |
| `edgehist web` | Start the local archive browser. |

## Search Options

`edgehist search` supports:

```powershell
edgehist search "keyword" `
  --type all `
  --since 2026-01-01 `
  --until 2026-12-31 `
  --domain example.com `
  --limit 50
```

Supported `--type` values:

- `all`
- `history`
- `search`
- `download`

Dates use local `YYYY-MM-DD` input and are converted to UTC internally.

## Scheduled Import

Preview the Windows task command without changing the system:

```powershell
edgehist schedule install --time 02:00 --dry-run
```

Install a daily import task:

```powershell
edgehist schedule install --time 02:00
```

Inspect the task:

```powershell
edgehist schedule status
```

Remove it:

```powershell
edgehist schedule remove
```

The scheduled task runs:

```powershell
python -m edgehist ingest
```

## Data Location

By default, the archive database is stored under:

```text
%LOCALAPPDATA%\EdgeHistoryArchive\edge_archive.db
```

Override it with `--db` on any command:

```powershell
edgehist ingest --db D:\edge_archive\edge_archive.db
edgehist search "keyword" --db D:\edge_archive\edge_archive.db
```

Edge source profiles are discovered from:

```text
%LOCALAPPDATA%\Microsoft\Edge\User Data\Default\History
%LOCALAPPDATA%\Microsoft\Edge\User Data\Profile *\History
```

The source database is copied with the SQLite backup API before parsing, so imports can use a consistent snapshot while Edge is open.

## Privacy Notes

The archive database may contain sensitive browsing data:

- visited URLs
- page titles
- search terms
- download paths
- source URLs for downloads

Keep the database in a private user directory and do not commit it to Git. The repository `.gitignore` excludes common generated artifacts and local data directories.

The archive records the source `History` path in `profiles` and `imports` so failed or partial imports can be audited. Keep the database in a private user directory.

## Development

Install development tools:

```powershell
python -m pip install -e ".[dev]"
```

Run tests with the standard library test runner:

```powershell
python -m unittest discover -s tests -v
```

The tests create temporary SQLite fixtures and do not read the real Edge history database.

Build release artifacts:

```powershell
python -m build
python -m twine check dist/*
```

## Limitations

- Only Microsoft Edge on Windows is supported.
- Already deleted Edge history cannot be recovered.
- InPrivate browsing history is not available.
- The archive database is not encrypted.
- Download records can include local file paths.
