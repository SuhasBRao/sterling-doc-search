# Sterling documentation search

Local-first search for Sterling OMS documentation, with a terminal UI and optional-to-disable System One reranking. The app has no third-party runtime dependencies. It does not modify the documentation corpus.

## Setup

The documentation corpus is not bundled. By default, the CLI looks for `~/xapidocs`; place or symlink your IBM `xapidocs` corpus there, or point the CLI to it with `--docs-root` / `STERLING_DOCS_ROOT`.

```bash
cd ~/sterling-doc-search
# Either place the corpus at ~/xapidocs, or set its location:
export STERLING_DOCS_ROOT=/path/to/xapidocs
./sterling-search index
./sterling-search
```

You can also pass `--docs-root /path/to/xapidocs` to `index`, `search`, or `tui`.

By default, the sidecar index lives under `data/indexes/`, named from the canonical docs path and optional fix-pack label. API Javadocs, REST HTML, and property references are indexed by default. Core Java docs remain opt-in:

```bash
./sterling-search index --docs-root /path/to/xapidocs --version 10.0.0.1 \
  --kind api rest property core
```

`--version` (also `--fix-pack`) keeps multiple fix packs at one path in separate indexes. The CLI records the source path and label in the index and rejects mismatched reuse. Indexes are stored outside the docs tree. Re-indexing updates changed files and removes deleted entries; add `--rebuild` to recreate a source/version index from scratch.

## Terminal UI

Run `./sterling-search` or `./sterling-search tui`. The header shows the selected docs root, version, index, and AI provider/model (local or cloud). The status bar shows the active kind, scope, provider, and AI state. Type a question and press Enter; `e` edits the current query, and `r` reruns it.

| Key | Action |
|---|---|
| `j` / `k` or arrows | Move through results |
| `[` / `]` or Page Up / Page Down | Scroll selected-document details |
| `a` | Toggle System One ranking and rerun |
| `/` | Open the slash-command prompt |
| `e` | Edit the current query |
| `o` | Open the selected source document in the system browser |
| `q` | Quit |

The interface shows search/ranking status, selected kind/scope/package, source, excerpt, BM25 score, System One candidate probability, and model confidence. If the model is unavailable, the lexical results remain visible along with the reason.

### Slash commands

Typing `/` opens a command prompt with matching suggestions and descriptions. `Tab` completes (or cycles through) suggestions, `Enter` runs the command, and `Esc` cancels.

| Command | Action |
|---|---|
| `/help` | Show slash-command help |
| `/api <q>` | Search OOB Java APIs only |
| `/ue <q>` | Search user exits (`japi/ue`) only |
| `/schema <q>` | Search XSD/XML/JSON schema and message docs only |
| `/property <q>` | Search property reference entries only |
| `/rest <q>` | Search REST API docs only |
| `/all <q>` | Search all kinds and scopes with no scope preference |
| `/scope auto\|oob\|ue\|schema\|all` | Set the search scope (reruns an active query) |
| `/ai on\|off` | Enable or disable System One reranking |
| `/provider local\|sarvam\|remote` | Switch provider; reports missing configuration without making a request |
| `/limit N` | Set the maximum number of results |
| `/clear` | Clear results and the current query |
| `/quit` | Exit the TUI |

## Scopes and package-aware ranking

API results are labeled with their scope and package, for example `[API·OOB] createOrder — com.yantra.api.omp.order`, `[API·UE]`, `[API·OTHER]`, or `[SCHEMA]`. Scope metadata is derived from the document path:

- `api_javadocs/com/yantra/api/...` — Out-of-box Java APIs (`oob`)
- `api_javadocs/com/yantra/**/japi/ue/...` — User exits (`ue`)
- `api_javadocs/XSD|XML|JSON/...` — Schema and message docs (`schema`)
- Other `com/...` API Javadocs — `other`
- Javadoc navigation pages are excluded from the index

Use `--scope auto|oob|ue|schema|all` on `search` or `tui` (default `auto`). Explicit scopes filter in SQL before the candidate limit. In `auto` mode, query cues select a scope: user-exit terms such as “user exit”, “UE”, “extension point”, “customization”, “override”, or “hook” prefer `ue`; strong schema terms such as “XSD”, “XML”, “JSON”, “schema”, or “template” prefer `schema`; API terms such as “API”, “OOB”, “Java”, “method”, “interface”, or “operation” prefer `oob`; property questions (including “setting(s)”, “tunable”, or “controlled by”) prefer property entries. Generic “message”/“payload” wording is a soft schema cue: it prefers `schema` only when no stronger intent (property or explicit API/OOB wording) wins, so “order message” prefers schema while “send message API” stays OOB. REST wording such as “REST”, “restful”, “endpoint”, “HTTP(S)”, “URL/URI”, “Swagger”, or “OpenAPI” narrows the default kinds to REST docs and removes the cue words from the FTS query. With no cues, API results prefer OOB, then user exits, other APIs, and schemas, so schema docs cannot crowd out API results; non-API kinds (property, REST) share the top scope priority with OOB so they are not unconditionally buried behind OOB APIs. Exact identifiers still match across scopes. If an explicit or inferred scope has no hits, search falls back to a broader scope and reports a warning.

Identifiers are matched by camelCase/word tokens, order-insensitively: a query such as `order status update` matches `changeOrderStatus` and `updateOrderStatus` (including conservative word variants such as update/change). Exact identifier matches rank highest, followed by identifier-token matches, scope priority, kind priority (core docs are demoted), identifier precision, and BM25. `--scope all` disables scope preference. Lexical-only checks work without a model via `--no-rerank`, for example:

```bash
./sterling-search search "which API creates an order" --no-rerank
./sterling-search search "which user exit validates order" --no-rerank
./sterling-search search "order status update" --no-rerank
./sterling-search search "XSD for order" --no-rerank --scope auto
./sterling-search search "which property controls bulk message sending" --no-rerank
./sterling-search search "bulk message sending setting" --no-rerank
./sterling-search search "REST endpoint for order" --no-rerank
```

Property lookups can use either the exact dotted key or a natural-language description:

```bash
./sterling-search search "agent.bulk.sender.enabled" --no-rerank
./sterling-search search "which property controls bulk message sending" --no-rerank
```

Property results point to the matching anchor inside the source HTML, which the TUI opens with `o`.

For a one-off query, the CLI also supports:

```bash
./sterling-search search "where is an order's status updated?"
./sterling-search search "where is an order's status updated?" --no-rerank
```

## Local System One ranking

AI ranking is enabled by default for interactive and one-shot search. Retrieval happens first using local SQLite FTS5 and exact API/property-identifier matching; System One only chooses among at most 10 retrieved candidates. Conservative suffix and camel-case expansion helps natural-language terms such as “creates an order” match identifiers like `createOrder`, and matching identifiers are prioritized ahead of general lexical results. The model receives the question and short candidate identifiers, source paths, and excerpts—not the corpus. Its returned choice/probabilities are validated against that shortlist, so it cannot add API names or search results. The CLI displays model confidence separately from candidate probabilities and BM25.

The model must already be installed in your local Ollama:

```bash
ollama pull tev1:4b
```

That command downloads the model; the CLI never downloads models automatically. Ollama System One is called at `/v1/systemone` using its typed `choice` request format. The app tries endpoints in this order: `--model-endpoint`, `STERLING_MODEL_ENDPOINT`, `OLLAMA_HOST`, loopback `127.0.0.1:11434`, then the detected WSL default gateway on port 11434. In WSL this gateway is often the Windows-hosted Ollama service. Only HTTP loopback or the detected WSL gateway is allowed for the local provider; public and other remote hosts are rejected. The request is bounded below 60 KiB. With the default local provider, no docs or queries are sent to cloud services.

## Opt-in cloud System One providers

The default provider remains `local`. Cloud requests happen only when `--provider sarvam` or `--provider remote` is explicitly selected. In that case the natural-language query and up to 10 retrieved candidate identifiers, source paths, and short excerpts are sent to the configured endpoint for reranking. The documentation corpus and SQLite index stay local; the full corpus is never uploaded. One-shot `search` prints this disclosure before ranking, and the TUI displays it in its status line.

Sarvam uses its System One API with `sarvam-prism` by default (`clef` is also available), and reads the key only from the named environment variable:

```bash
export SARVAM_API_KEY="your-key"
./sterling-search search "which API creates an order" --provider sarvam
./sterling-search tui --provider sarvam
./sterling-search search "which API creates an order" --provider sarvam --model clef
```

The default endpoint is `https://api.sarvam.ai/v2/systemone`; use `--model-endpoint` to override it. The API key is never accepted as a command-line value or printed. To use a differently named environment variable, pass `--api-key-env VARIABLE_NAME`.

For another System One-compatible service, configure its HTTPS endpoint and model. The API key is optional and, when set, is sent as a Bearer token:

```bash
export STERLING_MODEL_ENDPOINT="https://rank.example/v2"
export STERLING_MODEL="your-model"
export STERLING_MODEL_API_KEY="your-key"  # optional
./sterling-search tui --provider remote
./sterling-search search "which API creates an order" --provider remote
```

Alternatively, pass `--model-endpoint` and `--model`; `--api-key-env` selects the optional key variable (default `STERLING_MODEL_API_KEY`). HTTPS endpoints may be remote for these explicitly selected providers. HTTP is accepted only for loopback or the detected WSL host gateway, for local testing. Sarvam endpoints require HTTPS. Cloud-provider requests time out after 60 seconds; unavailable providers, missing configuration, and HTTP errors fall back to lexical results with a concise warning. Do not use cloud providers for documentation that must not leave the machine.

## How indexing works

The indexer walks only the selected local doc trees and extracts text from API HTML/XML/XSD/JSON and REST HTML. Property documentation under `propertydocs/files/` is split into one index entry per property row, preserving exact dotted identifiers such as `agent.bulk.sender.enabled`, DB support, attributes, descriptions, source file, and an HTML anchor in the source path. Navigation and duplicate category/overview pages are skipped; a property file without parseable rows is indexed as one fallback entry. Core Java docs remain opt-in with `--kind core`.

The index stores document metadata/text in SQLite and an FTS5 inverted index for lexical retrieval. Exact identifier matches are prioritized; BM25 supplies lexical ranking for other matches. Source path and fix-pack label partition the index. Repeated indexing skips files with unchanged size and modification time, replaces all property entries when a source file changes, and removes stale/deleted entries. Run `./sterling-search index` to add properties to an existing API/REST database; this refreshes only changed/new/deleted files and does not require `--rebuild`. Use `index --rebuild` only if files were replaced while preserving their timestamps or the index otherwise needs to be recreated.

## Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
