from __future__ import annotations

import html as html_lib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

from sterling_doc_search.__main__ import (
    APP_ROOT,
    DEFAULT_KINDS,
    INDEX_DIR,
    KINDS,
    SCOPES,
    SearchResult,
    _query_terms,
    _snippet,
    default_index_path,
    run_search,
)
from sterling_doc_search.tui import (
    SLASH_COMMANDS,
    SlashState,
    apply_slash_command,
    parse_slash_command,
    slash_suggestions,
)

DEFAULT_TOOLKIT_DOCS_ROOT = Path(
    os.environ.get("STERLING_DOCS_ROOT")
    or os.environ.get("XAPIDOCS_DIR")
    or str(Path.home() / "xapidocs")
).expanduser()


class BridgeState:
    def __init__(self) -> None:
        self.docs_root: Path = DEFAULT_TOOLKIT_DOCS_ROOT
        self.version: str | None = os.environ.get("STERLING_VERSION") or None
        self.db_path: Path = self._resolve_initial_db()

    def _resolve_initial_db(self) -> Path:
        env_db = os.environ.get("STERLING_DB_PATH")
        if env_db:
            return Path(env_db).expanduser()
        candidate = default_index_path(self.docs_root, self.version)
        if candidate.is_file():
            return candidate
        if INDEX_DIR.is_dir():
            existing = sorted(INDEX_DIR.glob("*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
            if existing:
                return existing[0]
        return candidate

    def status(self) -> dict[str, Any]:
        total_docs = 0
        db_exists = self.db_path.is_file()
        if db_exists:
            conn = sqlite3.connect(self.db_path)
            try:
                total_docs = int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
            finally:
                conn.close()
        return {
            "available": db_exists,
            "docsRoot": str(self.docs_root),
            "dbPath": str(self.db_path),
            "version": self.version,
            "totalDocs": total_docs,
            "scopes": list(SCOPES),
            "kinds": list(KINDS.keys()),
            "slashCommands": [
                {"name": s.name, "usage": s.usage, "description": s.description}
                for s in SLASH_COMMANDS
                if s.name != "/quit"
            ],
            "systemOneConfigured": bool(
                os.environ.get("SYSTEM_ONE_URL") or os.environ.get("STERLING_MODEL_ENDPOINT")
            ),
        }

    def configure(self, docs_root: str | None, version: str | None, db_path: str | None) -> dict[str, Any]:
        next_root = Path(docs_root.strip()) if docs_root and docs_root.strip() else self.docs_root
        next_version = version.strip() if version and version.strip() else None
        next_db = Path(db_path.strip()) if db_path and db_path.strip() else default_index_path(next_root, next_version)
        if not next_db.is_file() and not db_path and self.db_path.is_file() and next_version is None:
            next_db = self.db_path
        if not next_db.is_file():
            return {
                "available": False,
                "docsRoot": str(next_root),
                "dbPath": str(next_db),
                "version": next_version,
                "error": f"SQLite index not found at {next_db}. Run sterling-search index for this toolkit/fix-pack first.",
            }
        self.docs_root = next_root
        self.version = next_version
        self.db_path = next_db
        return self.status()


def _detect_deprecation(body: str) -> tuple[bool, str | None, str | None]:
    head = body[:360].lstrip()
    if not (head.startswith("Deprecated.") or "Deprecated. Replaced by " in head):
        return False, None, None
    m = re.search(r"Replaced by\s+([A-Za-z0-9_$.]+)", head)
    replacement = m.group(1) if m else None
    end = head.find(". ")
    note = head[: end + 1] if end > 0 else head[:180]
    return True, note, replacement


def _preferred_tab(query: str) -> str | None:
    low = query.lower()
    if re.search(r"\binput\s+xml\b", low):
        return "input"
    if re.search(r"\boutput\s+xml\b", low):
        return "output"
    if re.search(r"\berror\s+xml\b", low):
        return "error"
    return None


def _result_to_dict(r: SearchResult, terms: list[str]) -> dict[str, Any]:
    deprecated, deprecation_note, replacement_name = _detect_deprecation(r.body)
    return {
        "id": r.path,
        "kind": r.kind,
        "apiScope": r.api_scope,
        "packageName": r.package,
        "identifier": r.identifier,
        "title": r.title,
        "path": r.path,
        "snippet": _snippet(r.body, terms, maximum=220),
        "deprecated": deprecated,
        "deprecationNote": deprecation_note,
        "replacementName": replacement_name,
        "exact": r.exact,
    }


def handle_search(state: BridgeState, payload: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    raw_query = str(payload.get("query") or "")
    scope = str(payload.get("scope") or "auto")
    if scope not in SCOPES:
        scope = "auto"
    raw_kinds = payload.get("kinds")
    kinds = [str(k) for k in raw_kinds] if isinstance(raw_kinds, list) and raw_kinds else list(DEFAULT_KINDS)
    explicit_kinds = bool(payload.get("explicitKinds"))
    limit = int(payload.get("limit") or 25)
    use_ai = bool(payload.get("useSystemOne"))

    slash_info: dict[str, Any] | None = None
    effective_query = raw_query.strip()

    if effective_query.startswith("/"):
        suggestions = [
            {
                "command": s.command,
                "completion": s.completion,
                "usage": s.usage,
                "description": s.description,
            }
            for s in slash_suggestions(effective_query)
        ]
        parsed = parse_slash_command(effective_query)
        if parsed.valid and parsed.name not in {"/help", "/clear", "/quit"}:
            slash_state = SlashState(
                query="",
                kinds=tuple(kinds),
                kind_explicit=explicit_kinds,
                scope=scope,
                use_ai=use_ai,
                limit=limit,
            )
            slash_res = apply_slash_command(slash_state, effective_query)
            slash_info = {
                "command": parsed.name,
                "message": slash_res.message,
                "suggestions": suggestions,
            }
            if not slash_res.rerun:
                return {
                    "query": raw_query,
                    "results": [],
                    "scopeUsed": slash_res.state.scope,
                    "effectiveKinds": list(slash_res.state.kinds),
                    "warning": slash_res.message,
                    "slashInfo": slash_info,
                    "preferredTab": None,
                    "latencyMs": max(1, int((time.perf_counter() - started) * 1000)),
                    "systemOneUsed": False,
                }
            effective_query = slash_res.state.query
            kinds = list(slash_res.state.kinds)
            explicit_kinds = slash_res.state.kind_explicit
            scope = slash_res.state.scope
            limit = slash_res.state.limit
        else:
            return {
                "query": raw_query,
                "results": [],
                "scopeUsed": scope,
                "effectiveKinds": kinds,
                "warning": parsed.error if not parsed.valid else None,
                "slashInfo": {
                    "command": parsed.name,
                    "message": parsed.error or "Type a query after the slash command",
                    "suggestions": suggestions,
                },
                "preferredTab": None,
                "latencyMs": max(1, int((time.perf_counter() - started) * 1000)),
                "systemOneUsed": False,
            }

    if not effective_query:
        # Return curated/recent slice from SQLite without inventing results
        conn = sqlite3.connect(state.db_path)
        try:
            rows = conn.execute(
                """
                SELECT id, kind, path, title, identifier, body, package, api_scope
                FROM documents
                WHERE kind = 'api' AND api_scope = 'oob'
                ORDER BY identifier ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        results = [
            _result_to_dict(
                SearchResult(
                    row_id=r[0],
                    kind=r[1],
                    path=r[2],
                    title=r[3],
                    identifier=r[4],
                    body=r[5],
                    bm25=0.0,
                    exact=False,
                    identifier_match=False,
                    package=r[6] or "",
                    api_scope=r[7] or "",
                ),
                [],
            )
            for r in rows
        ]
        return {
            "query": raw_query,
            "results": results,
            "scopeUsed": scope,
            "effectiveKinds": kinds,
            "warning": None,
            "slashInfo": slash_info,
            "preferredTab": None,
            "latencyMs": max(1, int((time.perf_counter() - started) * 1000)),
            "systemOneUsed": False,
        }

    outcome = run_search(
        state.db_path,
        effective_query,
        kinds,
        limit,
        use_ai,
        None,
        None,
        scope=scope,
        explicit_kinds=explicit_kinds,
    )
    _, terms, _ = _query_terms(effective_query)
    return {
        "query": raw_query,
        "results": [_result_to_dict(r, terms) for r in outcome.results],
        "scopeUsed": outcome.scope_used,
        "effectiveKinds": list(outcome.effective_kinds),
        "warning": outcome.warning,
        "slashInfo": slash_info,
        "preferredTab": _preferred_tab(effective_query),
        "latencyMs": max(1, int((time.perf_counter() - started) * 1000)),
        "systemOneUsed": bool(outcome.ranking),
    }


def _resolve_rel(from_rel: str, href: str) -> str | None:
    if not href or href.startswith(("http://", "https://", "#")):
        return None
    clean = href.split("#")[0].split("?")[0].strip()
    if not clean:
        return None
    parts = from_rel.replace("\\", "/").split("/")[:-1]
    for seg in clean.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    return "/".join(parts)


def _safe_read_text(root: Path, rel_path: str | None) -> str | None:
    if not rel_path:
        return None
    base = rel_path.partition("#")[0]
    try:
        resolved_root = root.resolve()
        target = (resolved_root / base).resolve()
        target.relative_to(resolved_root)
        if target.is_file():
            return target.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None
    return None


def _strip_tags(raw: str) -> str:
    cleaned = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html_lib.unescape(cleaned)).strip()


def _extract_xml_artifact(root: Path, doc_rel: str, html_text: str, kind: str) -> dict[str, Any] | None:
    if kind == "input":
        m = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Input\s+XML\s*(?:</a>)?', html_text, re.I)
        dm = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Input\s+DTD\s*(?:</a>)?', html_text, re.I)
    elif kind == "output":
        m = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Output\s+XML\s*(?:</a>)?', html_text, re.I)
        dm = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Output\s+DTD\s*(?:</a>)?', html_text, re.I)
    else:
        m = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Error\s+XML\s*(?:</a>)?', html_text, re.I)
        dm = re.search(r'<a\s+[^>]*href="([^"]+)"[^>]*>\s*Error\s+DTD\s*(?:</a>)?', html_text, re.I)

    if not m:
        return None

    schema_html_path = _resolve_rel(doc_rel, m.group(1))
    dtd_path = _resolve_rel(doc_rel, dm.group(1)) if dm else None
    xml_path = None
    xsd_path = None
    schema_summary = None

    schema_html = _safe_read_text(root, schema_html_path)
    if schema_html and schema_html_path:
        xm = re.search(r'<a\s+[^>]*href="([^"]+\.xml)"[^>]*>\s*XML\s*</a>', schema_html, re.I)
        xsm = re.search(r'<a\s+[^>]*href="([^"]+\.xsd)"[^>]*>\s*XML\s*Schema\s*</a>', schema_html, re.I)
        dtm = re.search(r'<a\s+[^>]*href="([^"]+dtd\.txt)"[^>]*>\s*DTD\s*</a>', schema_html, re.I)
        if xm:
            xml_path = _resolve_rel(schema_html_path, xm.group(1))
        if xsm:
            xsd_path = _resolve_rel(schema_html_path, xsm.group(1))
        if dtm and not dtd_path:
            dtd_path = _resolve_rel(schema_html_path, dtm.group(1))
        desc_m = re.search(r'<td[^>]*class="protectedtext"[^>]*>([\s\S]{20,600}?)</td>', schema_html, re.I)
        if desc_m:
            s = _strip_tags(desc_m.group(1))
            if s and not s.startswith("View XML"):
                schema_summary = s

    return {
        "kind": kind,
        "schemaHtmlPath": schema_html_path,
        "xmlPath": xml_path,
        "xmlContent": _safe_read_text(root, xml_path),
        "xsdPath": xsd_path,
        "dtdPath": dtd_path,
        "dtdContent": _safe_read_text(root, dtd_path),
        "schemaSummary": schema_summary,
    }


def handle_detail(state: BridgeState, doc_path: str) -> dict[str, Any] | None:
    conn = sqlite3.connect(state.db_path)
    try:
        row = conn.execute(
            """
            SELECT id, kind, path, title, identifier, body, package, api_scope
            FROM documents
            WHERE path = ?
            """,
            (doc_path,),
        ).fetchone()
    finally:
        conn.close()

    if not row:
        return None

    _, kind, rel_path, title, identifier, body, package, api_scope = row
    deprecated, deprecation_note, replacement_name = _detect_deprecation(body)
    replacement_path: str | None = None

    raw_text = _safe_read_text(state.docs_root, rel_path)
    description = body
    artifacts: dict[str, Any] = {"input": None, "output": None, "error": None}
    schema_content: str | None = None

    if kind == "api" and api_scope in {"oob", "ue", "other"} and raw_text:
        # Extract clean Javadoc description
        desc_m = re.search(
            r'<section class="class-description"[\s\S]*?<div class="block">([\s\S]*?)</div>\s*(?:<dl|</section>)',
            raw_text,
            re.I,
        )
        if desc_m:
            description = _strip_tags(desc_m.group(1))
        else:
            blk = re.search(r'<div class="block">([\s\S]*?)</div>', raw_text, re.I)
            if blk:
                description = _strip_tags(blk.group(1))

        # Check deprecation comment for exact replacement HTML link
        cm = re.search(r'<div class="deprecation-comment">([\s\S]*?)</div>', raw_text, re.I)
        if cm:
            deprecated = True
            deprecation_note = _strip_tags(cm.group(1))
            lm = re.search(r'<a\s+[^>]*href="([^"]+\.html)"[^>]*>([\s\S]*?)</a>', cm.group(1), re.I)
            if lm:
                replacement_name = _strip_tags(lm.group(2))
                replacement_path = _resolve_rel(rel_path, lm.group(1))

        artifacts = {
            "input": _extract_xml_artifact(state.docs_root, rel_path, raw_text, "input"),
            "output": _extract_xml_artifact(state.docs_root, rel_path, raw_text, "output"),
            "error": _extract_xml_artifact(state.docs_root, rel_path, raw_text, "error"),
        }
    elif kind == "api" and api_scope == "schema":
        schema_content = raw_text
        if rel_path.endswith(".html") and raw_text:
            base = rel_path.rsplit("/", 1)[-1].replace(".html", "")
            # Check if a matching XML sample exists
            xm = re.search(r'<a\s+[^>]*href="([^"]+\.xml)"[^>]*>\s*XML\s*</a>', raw_text, re.I)
            xml_p = _resolve_rel(rel_path, xm.group(1)) if xm else None
            artifacts["input"] = {
                "kind": "input",
                "schemaHtmlPath": rel_path,
                "xmlPath": xml_p,
                "xmlContent": _safe_read_text(state.docs_root, xml_p),
                "xsdPath": None,
                "dtdPath": None,
                "dtdContent": None,
                "schemaSummary": f"Schema reference for {base}",
            }

    return {
        "doc": {
            "id": rel_path,
            "kind": kind,
            "apiScope": api_scope or "",
            "packageName": package or "",
            "identifier": identifier,
            "title": title,
            "path": rel_path,
            "description": description,
            "deprecated": deprecated,
            "deprecationNote": deprecation_note,
            "replacementName": replacement_name,
            "replacementPath": replacement_path,
            "schemaContent": schema_content,
        },
        "artifacts": artifacts,
    }


def main() -> None:
    state = BridgeState()
    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        req_id = None
        try:
            req = json.loads(text)
            req_id = req.get("id")
            op = req.get("op")
            if op == "status":
                result = state.status()
            elif op == "configure":
                result = state.configure(
                    req.get("docsRoot"),
                    req.get("version"),
                    req.get("dbPath"),
                )
            elif op == "search":
                result = handle_search(state, req)
            elif op == "detail":
                result = handle_detail(state, str(req.get("path") or ""))
            else:
                result = {"error": f"Unknown op: {op}"}
            sys.stdout.write(json.dumps({"id": req_id, "ok": True, "result": result}) + "\n")
        except Exception as exc:  # pragma: no cover
            sys.stdout.write(json.dumps({"id": req_id, "ok": False, "error": str(exc)}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
