# Sterling documentation search (CLI + Web UI)

Local-first search for IBM Sterling OMS documentation, combining:
1. **Python CLI & TUI** (`src/sterling_doc_search`) backed by a local SQLite FTS5 index (`data/indexes/`).
2. **Search-first Web UI** (`ui/`) built with React, Vite, TypeScript, and `@json-render/react` that shares the exact same Python CLI search, scopes, and SQLite index.

The IBM `xapidocs` corpus is **never bundled** and never modified. All searches run locally by default.

---

## Prerequisites

- **Python 3.10+** (standard library only — zero third-party Python runtime dependencies)
- **Node.js 20+** and **npm** (for the Web UI in `ui/`)
- A local read-only IBM Sterling OMS `xapidocs` directory (e.g., from your Sterling devtoolkit)

---

## Install from a clean checkout

```powershell
git clone https://github.com/SuhasBRao/sterling-doc-search.git
cd sterling-doc-search

# 1. Point to your local read-only xapidocs directory
$env:STERLING_DOCS_ROOT = "C:\path\to\xapidocs"
# Example for WSL devtoolkit:
# $env:STERLING_DOCS_ROOT = "\\wsl.localhost\Ubuntu-24.04\home\<user>\devtoolkit_docker\<runtime>\xapidocs"

# 2. Build the local SQLite index (stored in data\indexes\)
$env:PYTHONPATH = "$PWD\src"
python -m sterling_doc_search index --docs-root $env:STERLING_DOCS_ROOT

# 3. Install Web UI dependencies and build
cd ui
npm install
npm run build
```

---

## Managing the Web UI on Windows (PowerShell)

### Start (Production Preview — recommended for daily use)

```powershell
cd D:\Projects\SterlingSearch\sterling-doc-search\ui
$env:STERLING_DOCS_ROOT = "\\wsl.localhost\Ubuntu-24.04\home\rao\devtoolkit_docker\runtime_2026_11_12_18_33_20\xapidocs"
npx vite preview --host 127.0.0.1 --port 4173 --strictPort
```

Open `http://127.0.0.1:4173/` in your browser. Press `Ctrl+K` anytime to focus the search bar.

### Start in Development Mode (hot reload)

```powershell
cd D:\Projects\SterlingSearch\sterling-doc-search\ui
$env:STERLING_DOCS_ROOT = "\\wsl.localhost\Ubuntu-24.04\home\rao\devtoolkit_docker\runtime_2026_11_12_18_33_20\xapidocs"
npm run dev
```

### Stop the Web UI server

Press `Ctrl+C` in the terminal running `vite preview` or `npm run dev`. If running in the background:

```powershell
# Find the process listening on port 4173 and stop it by PID
Get-NetTCPConnection -LocalPort 4173 -ErrorAction SilentlyContinue |
  Select-Object -ExpandProperty OwningProcess -Unique |
  ForEach-Object { Stop-Process -Id $_ -Force }
```

### Restart after pulling updates or changing code

```powershell
cd D:\Projects\SterlingSearch\sterling-doc-search
git pull origin main

# Rebuild UI and restart preview
cd ui
npm install
npm run build
npx vite preview --host 127.0.0.1 --port 4173 --strictPort
```

---

## Configuring `xapidocs` and fix packs

### Index location & refresh

Indexes are stored outside your `xapidocs` tree under `data/indexes/`, named from the canonical docs path hash and optional fix-pack version label:

```powershell
cd D:\Projects\SterlingSearch\sterling-doc-search
$env:PYTHONPATH = "$PWD\src"

# Default index (API Javadocs, REST, and Property docs)
python -m sterling_doc_search index --docs-root $env:STERLING_DOCS_ROOT

# Fix-pack / versioned index (keeps multiple fix packs separate)
python -m sterling_doc_search index --docs-root $env:STERLING_DOCS_ROOT --version 10.0.0.1 --kind api rest property core

# Force full rebuild
python -m sterling_doc_search index --docs-root $env:STERLING_DOCS_ROOT --rebuild
```

### Switching toolkit path or fix pack in the Web UI

1. Click **Toolkit & fix-pack** in the top-right meta bar.
2. Enter the local `xapidocs` directory and optional fix-pack version label.
3. Click **Apply** (requires a matching SQLite index in `data/indexes/`, or set `STERLING_DB_PATH`).

---

## Shared SQLite Mode vs Offline Folder Mode

- **Shared SQLite mode (default when running via `npm run dev` or `vite preview`)**:
  - Uses the Python CLI (`sterling_doc_search.web_bridge`) and local SQLite FTS5 index.
  - Supports all scopes (`Auto`, `OOB API`, `User Exit`, `Property`, `REST`, `Schema`, `All`), `/slash` commands (`/api`, `/ue`, `/schema`, `/property`, `/rest`, `/all`), typo tolerance, deprecation replacement links, Input/Output/Error XML/DTD/XSD inspection, and opening original local docs.
- **Offline folder mode (static build without a server)**:
  - Click **Offline folder** in the Web UI to pick a local `xapidocs` folder directly in the browser (`webkitdirectory`).
  - Indexes `com.yantra.api` Javadocs client-side and caches the compact index in `IndexedDB`.
  - Clearly labeled `Offline mode` in the status bar; `REST`, `Property`, and new-tab raw HTML links require the local server mode.

---

## CLI Usage & Scopes

```powershell
cd D:\Projects\SterlingSearch\sterling-doc-search
$env:PYTHONPATH = "$PWD\src"

# Interactive TUI
python -m sterling_doc_search --docs-root $env:STERLING_DOCS_ROOT

# One-shot lexical search
python -m sterling_doc_search search "api to update shipment" --docs-root $env:STERLING_DOCS_ROOT --no-rerank
python -m sterling_doc_search search "what is the api for modifying item" --docs-root $env:STERLING_DOCS_ROOT --no-rerank
python -m sterling_doc_search search "API to update inentory" --docs-root $env:STERLING_DOCS_ROOT --no-rerank
```

### Scopes & Slash Commands

Both the CLI and Web UI support:
- `auto`: infers scope from query cues (API/OOB, UE, property, REST, schema)
- `/api <q>` (`oob`): out-of-box `com.yantra.api` Java APIs
- `/ue <q>` (`ue`): user exits (`japi/ue`)
- `/schema <q>` (`schema`): XSD/XML/JSON schemas
- `/property <q>`: `yfs.properties` / property reference docs
- `/rest <q>`: Sterling REST v2 docs
- `/all <q>` (`all`): all kinds without scope preference

---

## Optional AI (System One) & Privacy

- **Off by default**: All searches run 100% locally via SQLite FTS5 + Python ranking. No data leaves your machine.
- **Opt-in System One reranking**:
  - In the CLI, use `--rerank` or `/ai on` with a configured local Ollama (`SYSTEM_ONE_URL` / `STERLING_MODEL_ENDPOINT`) or Sarvam endpoint.
  - In the Web UI, the **Use System One** checkbox appears only when `SYSTEM_ONE_URL` or `STERLING_MODEL_ENDPOINT` is configured in your environment, and starts unchecked.

---

## Running Tests

```powershell
# Python CLI tests (from repo root)
cd D:\Projects\SterlingSearch\sterling-doc-search
$env:PYTHONPATH = "$PWD\src"
python -m unittest discover -s tests -q

# Web UI tests and production build (from ui/)
cd D:\Projects\SterlingSearch\sterling-doc-search\ui
npm test
npm run build
```

---

## Troubleshooting

- **"No index loaded" in the Web UI**:
  - Verify `data\indexes\*.sqlite3` exists, or run `python -m sterling_doc_search index --docs-root <path>`.
  - Verify `STERLING_DOCS_ROOT` points to your `xapidocs` folder so XML/DTD/HTML files can be read.
- **Port `4173` already in use**:
  - Run the stop command above or start with `--port 4174`.
- **WSL `\\wsl.localhost\...` path is slow on first read**:
  - The first query warms the OS/9P file cache (~2s); subsequent searches and XML reads are much faster.
