from __future__ import annotations

import argparse
import hashlib
import html
import ipaddress
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
import difflib
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, Iterable


APP_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOCS_ROOT = Path(
    os.environ.get("STERLING_DOCS_ROOT", str(Path.home() / "xapidocs"))
).expanduser()
INDEX_DIR = APP_ROOT / "data" / "indexes"
DEFAULT_MODEL = "tev1:4b"
DEFAULT_SARVAM_MODEL = "sarvam-prism"
DEFAULT_SARVAM_ENDPOINT = "https://api.sarvam.ai/v2/systemone"
DEFAULT_REMOTE_ENDPOINT_ENV = "STERLING_MODEL_ENDPOINT"
DEFAULT_KINDS = ["api", "rest", "property"]
PROPERTY_INDEX_VERSION = "1"
SCOPE_METADATA_VERSION = "2"
SCOPES = ("auto", "oob", "ue", "schema", "all")
KINDS = {
    "api": ("api_javadocs", {".html", ".xml", ".xsd", ".json"}),
    "rest": ("restdoc", {".html"}),
    "property": ("propertydocs", {".html"}),
    "core": ("core_javadocs", {".html", ".xml"}),
}
NAV_API_PATHS = (
    "api_javadocs/allclasses-index.html",
    "api_javadocs/allpackages-index.html",
    "api_javadocs/constant-values.html",
    "api_javadocs/deprecated-list.html",
    "api_javadocs/help-doc.html",
    "api_javadocs/index-all.html",
    "api_javadocs/index.html",
    "api_javadocs/overview-summary.html",
    "api_javadocs/overview-tree.html",
    "api_javadocs/search.html",
    "api_javadocs/serialized-form.html",
)
API_SCOPE_PRIORITY = {"oob": 0, "ue": 1, "other": 2, "schema": 3}
KIND_PRIORITY = {"api": 0, "property": 0, "rest": 0, "core": 3}
STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from",
    "how", "i", "in", "is", "it", "of", "on", "or", "that", "the", "to",
    "what", "where", "which", "with",
}
TOKEN_RE = re.compile(r"[A-Za-z0-9_$.-]+")
WORD_RE = re.compile(r"[A-Za-z0-9_$]+")

_UE_CUE_PATTERNS = (
    r"(?<![a-z0-9_])user[-\s]+exits?(?![a-z0-9_])",
    r"(?<![a-z0-9_])ues?(?![a-z0-9_])",
    r"(?<![a-z0-9_])japi[.\s/-]+ue(?![a-z0-9_])",
    r"(?<![a-z0-9_])extension[-\s]+points?(?![a-z0-9_])",
    r"(?<![a-z0-9_])customi[sz]ations?(?![a-z0-9_])",
    r"(?<![a-z0-9_])overrides?(?![a-z0-9_])",
    r"(?<![a-z0-9_])hooks?(?![a-z0-9_])",
)
_STRONG_SCHEMA_CUE_PATTERNS = (
    r"(?<![a-z0-9_])xsds?(?![a-z0-9_])",
    r"(?<![a-z0-9_])xml(?![a-z0-9_])",
    r"(?<![a-z0-9_])json(?![a-z0-9_])",
    r"(?<![a-z0-9_])schemas?(?![a-z0-9_])",
    r"(?<![a-z0-9_])request\s*/\s*response[-\s]+templates?(?![a-z0-9_])",
    r"(?<![a-z0-9_])(?:request|response|message)[-\s]+templates?(?![a-z0-9_])",
)
_SOFT_SCHEMA_CUE_PATTERNS = (
    r"(?<![a-z0-9_])payloads?(?![a-z0-9_])",
    r"(?<![a-z0-9_])messages?(?![a-z0-9_])",
)
_SCHEMA_CUE_PATTERNS = _STRONG_SCHEMA_CUE_PATTERNS + _SOFT_SCHEMA_CUE_PATTERNS
_REST_CUE_PATTERNS = (
    r"(?<![a-z0-9_])rest(?:ful)?(?![a-z0-9_])",
    r"(?<![a-z0-9_])endpoints?(?![a-z0-9_])",
    r"(?<![a-z0-9_])https?(?![a-z0-9_])",
    r"(?<![a-z0-9_])urls?(?![a-z0-9_])",
    r"(?<![a-z0-9_])uris?(?![a-z0-9_])",
    r"(?<![a-z0-9_])swagger(?![a-z0-9_])",
    r"(?<![a-z0-9_])openapi(?![a-z0-9_])",
)
_OOB_CUE_PATTERNS = (
    r"(?<![a-z0-9_])apis?(?![a-z0-9_])",
    r"(?<![a-z0-9_])oob(?![a-z0-9_])",
    r"(?<![a-z0-9_])out[-\s]+of[-\s]+(?:the[-\s]+)?box(?![a-z0-9_])",
    r"(?<![a-z0-9_])java(?:docs?)?(?![a-z0-9_])",
    r"(?<![a-z0-9_])methods?(?![a-z0-9_])",
    r"(?<![a-z0-9_])interfaces?(?![a-z0-9_])",
    r"(?<![a-z0-9_])operations?(?![a-z0-9_])",
    r"(?<![a-z0-9_])services?(?![a-z0-9_])",
)
_PROPERTY_CUE_PATTERN = (
    r"(?<![a-z0-9_])(?:propert(?:y|ies)|settings?|tunables?)(?![a-z0-9_])"
)
_PROPERTY_PHRASE_PATTERN = r"(?<![a-z0-9_])controlled[-\s]+by(?![a-z0-9_])"
_SCOPE_CUE_WORDS = frozenset({
    "api", "apis", "oob", "out", "box", "java", "javadoc", "javadocs",
    "method", "methods", "interface", "interfaces", "operation", "operations",
    "service", "services", "user", "users", "exit", "exits", "ue", "ues",
    "japi", "extension", "extensions", "point", "points", "customization",
    "customizations", "customisation", "customisations", "override", "overrides",
    "hook", "hooks", "xsd", "xsds", "xml", "json", "schema", "schemas",
    "payload", "payloads", "message", "messages", "request", "response",
    "template", "templates", "property", "properties", "setting", "settings",
    "tunable", "tunables", "controlled", "rest", "restful", "endpoint",
    "endpoints", "http", "https", "url", "urls", "uri", "uris", "swagger",
    "openapi",
})
_IDENTIFIER_SYNONYMS = {
    "update": {"update", "change", "modify", "edit", "set", "adjust"},
    "change": {"change", "update", "modify", "edit", "manage"},
    "modify": {"modify", "change", "update", "edit", "manage"},
    "edit": {"edit", "change", "update", "modify", "manage"},
    "create": {"create", "add", "new", "manage"},
    "add": {"add", "create"},
    "delete": {"delete", "remove", "manage"},
    "remove": {"remove", "delete"},
    "get": {"get", "retrieve", "fetch"},
    "retrieve": {"retrieve", "get", "fetch"},
    "validate": {"validate", "validation", "verify", "check"},
    "verify": {"verify", "validate", "check"},
    "check": {"check", "validate", "verify"},
}
_TYPO_VOCAB = (
    "inventory", "adjust", "manage", "modify", "order", "shipment", "item",
    "release", "schedule", "reserve", "supply", "demand", "promotion",
    "price", "catalog", "organization", "enterprise", "customer", "invoice",
    "payment", "return", "transfer", "receipt", "receive", "task", "wave",
    "node", "capacity", "audit", "property", "sender",
)


class _HTMLText(HTMLParser):
    SKIPPED_TAGS = {"script", "style", "noscript", "nav", "header", "footer"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._title_depth = 0
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIPPED_TAGS:
            self._skip_depth += 1
        if tag == "title":
            self._title_depth += 1
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "dt", "dd"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIPPED_TAGS and self._skip_depth:
            self._skip_depth -= 1
        if tag == "title" and self._title_depth:
            self._title_depth -= 1
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "dt", "dd"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self.parts.append(data)
        if self._title_depth:
            self.title_parts.append(data)


class _PropertyRows(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[tuple[str, list[str]]] = []
        self.properties_file = ""
        self._in_row = False
        self._cells: list[list[str]] = []
        self._anchor = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "tr":
            self._in_row = True
            self._cells = []
            self._anchor = ""
        elif tag == "td" and self._in_row:
            self._cells.append([])
        elif tag == "a" and self._in_row and not self._anchor:
            self._anchor = attributes.get("name") or attributes.get("id") or ""
        elif tag in {"br", "p", "div"} and self._in_row and self._cells:
            self._cells[-1].append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"br", "p", "div"} and self._in_row and self._cells:
            self._cells[-1].append(" ")
        elif tag == "tr" and self._in_row:
            cells = [" ".join("".join(cell).split()) for cell in self._cells]
            if len(cells) >= 2 and cells[0].lower() == "file":
                self.properties_file = cells[1]
            if len(cells) >= 4 and cells[0].lower() != "name":
                self.rows.append((self._anchor, cells))
            self._in_row = False

    def handle_data(self, data: str) -> None:
        if self._in_row and self._cells:
            self._cells[-1].append(data)


@dataclass(frozen=True)
class SearchResult:
    row_id: int
    kind: str
    path: str
    title: str
    identifier: str
    body: str
    bm25: float
    exact: bool
    relevance: float | None = None
    identifier_match: bool = False
    package: str = ""
    api_scope: str = ""


@dataclass(frozen=True)
class ModelRanking:
    model: str
    selected_identifier: str
    confidence: float
    latency_ms: int
    response: dict[str, Any]


@dataclass(frozen=True)
class SearchOutcome:
    results: list[SearchResult]
    ranking: ModelRanking | None = None
    warning: str | None = None
    scope_used: str | None = None
    effective_kinds: tuple[str, ...] = ()


class ModelUnavailableError(OSError):
    pass


class ProviderConfigurationError(ValueError):
    pass


def _extract(path: Path, suffix: str) -> tuple[str, str]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".html":
        parser = _HTMLText()
        parser.feed(raw)
        title = " ".join(" ".join(parser.title_parts).split())
        text = " ".join(" ".join(parser.parts).split())
        return title, text
    if suffix in {".xml", ".xsd"}:
        try:
            root = ET.fromstring(raw)
            text = " ".join(" ".join(root.itertext()).split())
            title = root.attrib.get("name", "") or root.tag.rsplit("}", 1)[-1]
            return title, text
        except ET.ParseError:
            text = " ".join(re.sub(r"<[^>]+>", " ", raw).split())
            return path.stem, html.unescape(text)
    if suffix == ".json":
        try:
            payload = json.loads(raw)
            values: list[str] = []

            def visit(value: Any) -> None:
                if isinstance(value, dict):
                    for key, child in value.items():
                        values.append(str(key))
                        visit(child)
                elif isinstance(value, list):
                    for child in value:
                        visit(child)
                elif isinstance(value, (str, int, float, bool)):
                    values.append(str(value))

            visit(payload)
            return path.stem, " ".join(values)
        except json.JSONDecodeError:
            return path.stem, raw
    return path.stem, raw


def _files_for_kind(root: Path, kind: str) -> Iterable[Path]:
    dirname, extensions = KINDS[kind]
    source = root / dirname
    if not source.is_dir():
        raise FileNotFoundError(f"Documentation folder not found: {source}")
    for current, dirs, names in os.walk(source, followlinks=False):
        dirs.sort()
        for name in sorted(names):
            candidate = Path(current) / name
            if candidate.suffix.lower() in extensions:
                if kind == "property":
                    relative = candidate.relative_to(source)
                    if not relative.parts or relative.parts[0].lower() != "files":
                        continue
                yield candidate


def _property_documents(path: Path, relative: str) -> list[tuple[str, str, str, str]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    parser = _PropertyRows()
    parser.feed(raw)
    source_name = parser.properties_file or path.stem
    documents: list[tuple[str, str, str, str]] = []
    seen_names: set[str] = set()
    for anchor, cells in parser.rows:
        identifier = cells[0].strip()
        if not identifier or identifier.lower() in {"file", "category", "description"}:
            continue
        if not re.fullmatch(r"[A-Za-z0-9_$.\[\]-]+", identifier):
            continue
        if identifier in seen_names:
            continue
        seen_names.add(identifier)
        anchor = anchor or identifier
        title = f"{identifier} — {source_name}"
        body = " ".join(
            part for part in (
                identifier,
                f"Properties file: {source_name}",
                f"Source: {relative}",
                f"Database Support: {cells[1]}",
                cells[2],
                cells[3],
            ) if part
        )
        body = " ".join(body.split())
        documents.append((f"{relative}#{anchor}", title, identifier, body))
    if documents:
        return documents
    title, body = _extract(path, path.suffix.lower())
    return [(relative, f"{title} — {source_name}", path.stem, body)]


def _delete_document(connection: sqlite3.Connection, row_id: int) -> None:
    connection.execute("DELETE FROM documents_fts WHERE rowid = ?", (row_id,))
    connection.execute("DELETE FROM documents WHERE id = ?", (row_id,))


def classify_api_path(path: str) -> tuple[str, str]:
    """Return (package, api_scope) for an API documentation path."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    lower = normalized.lower()
    if lower in NAV_API_PATHS:
        return "", "nav"
    parts = [part for part in normalized.split("/") if part]
    package = ""
    if parts and parts[0].lower() == "api_javadocs" and len(parts) > 2:
        package = ".".join(parts[1:-1])
    suffix = PurePosixPath(lower).suffix
    is_schema = (
        len(parts) > 2
        and parts[0].lower() == "api_javadocs"
        and parts[1].lower() in {"xsd", "xml", "json"}
    ) or suffix in {".xsd", ".xml", ".json"}
    if is_schema:
        schema_label = ""
        if (
            len(parts) > 1
            and parts[0].lower() == "api_javadocs"
            and parts[1].lower() in {"xsd", "xml", "json"}
        ):
            schema_label = parts[1].upper()
        return schema_label, "schema"
    if lower.startswith("api_javadocs/com/yantra/api/"):
        return package, "oob"
    if "/japi/ue/" in f"/{lower}/":
        return package, "ue"
    return package, "other"


def classify_document_path(kind: str, path: str) -> tuple[str, str]:
    if kind != "api":
        return "", ""
    return classify_api_path(path)


def _ensure_scope_columns(connection: sqlite3.Connection) -> bool:
    columns = {row[1] for row in connection.execute("PRAGMA table_info(documents)")}
    added = False
    if "package" not in columns:
        connection.execute(
            "ALTER TABLE documents ADD COLUMN package TEXT NOT NULL DEFAULT ''"
        )
        added = True
    if "api_scope" not in columns:
        connection.execute(
            "ALTER TABLE documents ADD COLUMN api_scope TEXT NOT NULL DEFAULT ''"
        )
        added = True
    return added


def _migrate_scope_metadata(connection: sqlite3.Connection) -> None:
    updates: list[tuple[str, str, int]] = []
    nav_ids: list[int] = []
    for row_id, kind, path in connection.execute(
        "SELECT id, kind, path FROM documents"
    ):
        package, api_scope = classify_document_path(kind, path)
        if kind == "api" and api_scope == "nav":
            nav_ids.append(row_id)
        else:
            updates.append((package, api_scope, row_id))
    for row_id in nav_ids:
        _delete_document(connection, row_id)
    if updates:
        connection.executemany(
            "UPDATE documents SET package = ?, api_scope = ? WHERE id = ?",
            updates,
        )
    connection.execute(
        "INSERT OR REPLACE INTO index_metadata (key, value) VALUES (?, ?)",
        ("scope_metadata_version", SCOPE_METADATA_VERSION),
    )


def _index_property_files(
    connection: sqlite3.Connection,
    docs_root: Path,
) -> tuple[int, int, int]:
    existing_by_source: dict[str, list[tuple[int, str, int, int]]] = {}
    for row_id, stored_path, mtime_ns, size in connection.execute(
        "SELECT id, path, mtime_ns, size FROM documents WHERE kind = 'property'"
    ):
        base_path = stored_path.partition("#")[0]
        existing_by_source.setdefault(base_path, []).append(
            (row_id, stored_path, mtime_ns, size)
        )

    indexed = unchanged = removed = 0
    seen: set[str] = set()
    for path in _files_for_kind(docs_root, "property"):
        relative = path.relative_to(docs_root).as_posix()
        seen.add(relative)
        stat = path.stat()
        previous = existing_by_source.get(relative, [])
        if previous and all(
            prior_mtime == stat.st_mtime_ns and prior_size == stat.st_size
            for _, _, prior_mtime, prior_size in previous
        ):
            unchanged += len(previous)
            continue
        for row_id, _, _, _ in previous:
            _delete_document(connection, row_id)
        for stored_path, title, identifier, body in _property_documents(path, relative):
            cursor = connection.execute(
                """
                INSERT INTO documents
                    (path, kind, title, identifier, body, mtime_ns, size, package, api_scope)
                VALUES (?, 'property', ?, ?, ?, ?, ?, '', '')
                """,
                (stored_path, title, identifier, body, stat.st_mtime_ns, stat.st_size),
            )
            row_id = cursor.lastrowid
            connection.execute(
                "INSERT INTO documents_fts (rowid, title, identifier, body) VALUES (?, ?, ?, ?)",
                (row_id, title, identifier, body),
            )
            indexed += 1

    for base_path, previous in existing_by_source.items():
        if base_path not in seen:
            for row_id, _, _, _ in previous:
                _delete_document(connection, row_id)
                removed += 1
    return indexed, unchanged, removed


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30.0)
    try:
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY,
                path TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                identifier TEXT NOT NULL,
                body TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                size INTEGER NOT NULL,
                package TEXT NOT NULL DEFAULT '',
                api_scope TEXT NOT NULL DEFAULT ''
            )
            """
        )
        connection.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                title, identifier, body, tokenize = 'unicode61'
            )
            """
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS index_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        added_columns = _ensure_scope_columns(connection)
        metadata = dict(connection.execute("SELECT key, value FROM index_metadata"))
        if added_columns or metadata.get("scope_metadata_version") != SCOPE_METADATA_VERSION:
            _migrate_scope_metadata(connection)
        connection.commit()
    except Exception:
        connection.rollback()
        connection.close()
        raise
    return connection


def default_index_path(docs_root: Path, version: str | None = None) -> Path:
    source = os.path.normcase(str(docs_root.resolve()))
    source_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()[:12]
    label = (version or "").strip()
    safe_label = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip(".-")[:32] or "unversioned"
    version_hash = hashlib.sha256(label.encode("utf-8")).hexdigest()[:8]
    return INDEX_DIR / f"{safe_label}-{source_hash}-{version_hash}.sqlite3"


def _assert_index_outside_docs(db_path: Path, docs_root: Path) -> None:
    index = db_path.resolve()
    source = docs_root.resolve()
    try:
        index.relative_to(source)
    except ValueError:
        return
    raise ValueError(f"Index path must be outside the documentation tree: {index}")


def _validate_index_source(db_path: Path, docs_root: Path, version: str | None) -> None:
    if not db_path.is_file():
        raise FileNotFoundError(f"No index at {db_path}; run the index command first.")
    connection = sqlite3.connect(db_path)
    try:
        metadata = dict(connection.execute("SELECT key, value FROM index_metadata"))
    finally:
        connection.close()
    expected = {
        "source_root": str(docs_root.resolve()),
        "version": (version or "").strip(),
    }
    if any(metadata.get(key) != value for key, value in expected.items()):
        raise ValueError(
            "This index belongs to a different documentation path or version label. "
            "Index that source first or select its matching --docs-root/--version."
        )


def _rebuild_index(db_path: Path, docs_root: Path) -> None:
    _assert_index_outside_docs(db_path, docs_root)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


def index_corpus(
    db_path: Path,
    docs_root: Path,
    kinds: list[str],
    version: str | None = None,
) -> tuple[int, int, int]:
    docs_root = docs_root.resolve()
    _assert_index_outside_docs(db_path, docs_root)
    connection = _connect(db_path)
    indexed = unchanged = removed = 0
    try:
        metadata = dict(connection.execute("SELECT key, value FROM index_metadata"))
        expected = {
            "source_root": str(docs_root),
            "version": (version or "").strip(),
        }
        existing_count = connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        if not metadata and existing_count:
            raise ValueError(
                "The existing index has no source metadata; use --rebuild to replace it safely."
            )
        for key, value in expected.items():
            if key in metadata and metadata[key] != value:
                raise ValueError(
                    "This index belongs to a different documentation path or version label."
                )
            connection.execute(
                "INSERT OR REPLACE INTO index_metadata (key, value) VALUES (?, ?)",
                (key, value),
            )
        if "property" in kinds:
            property_format = metadata.get("property_index_version")
            if property_format != PROPERTY_INDEX_VERSION:
                old_property_rows = connection.execute(
                    "SELECT id FROM documents WHERE kind = 'property'"
                ).fetchall()
                for (row_id,) in old_property_rows:
                    _delete_document(connection, row_id)
                removed += len(old_property_rows)
                connection.execute(
                    "INSERT OR REPLACE INTO index_metadata (key, value) VALUES (?, ?)",
                    ("property_index_version", PROPERTY_INDEX_VERSION),
                )
        for kind in kinds:
            if kind == "property":
                added, same, deleted = _index_property_files(connection, docs_root)
                indexed += added
                unchanged += same
                removed += deleted
                connection.commit()
                continue
            seen: set[str] = set()
            existing = {
                path: (row_id, mtime_ns, size)
                for row_id, path, mtime_ns, size in connection.execute(
                    "SELECT id, path, mtime_ns, size FROM documents WHERE kind = ?",
                    (kind,),
                )
            }
            for path in _files_for_kind(docs_root, kind):
                relative = path.relative_to(docs_root).as_posix()
                package, api_scope = classify_document_path(kind, relative)
                if kind == "api" and api_scope == "nav":
                    continue
                seen.add(relative)
                stat = path.stat()
                prior = existing.get(relative)
                if prior and prior[1] == stat.st_mtime_ns and prior[2] == stat.st_size:
                    unchanged += 1
                    continue
                title, body = _extract(path, path.suffix.lower())
                identifier = path.stem
                if prior:
                    row_id = prior[0]
                    connection.execute("DELETE FROM documents_fts WHERE rowid = ?", (row_id,))
                    connection.execute(
                        """
                        UPDATE documents
                        SET kind = ?, title = ?, identifier = ?, body = ?, mtime_ns = ?,
                            size = ?, package = ?, api_scope = ?
                        WHERE id = ?
                        """,
                        (
                            kind, title, identifier, body, stat.st_mtime_ns, stat.st_size,
                            package, api_scope, row_id,
                        ),
                    )
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO documents
                            (path, kind, title, identifier, body, mtime_ns, size, package, api_scope)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            relative, kind, title, identifier, body, stat.st_mtime_ns,
                            stat.st_size, package, api_scope,
                        ),
                    )
                    row_id = cursor.lastrowid
                connection.execute(
                    "INSERT INTO documents_fts (rowid, title, identifier, body) VALUES (?, ?, ?, ?)",
                    (row_id, title, identifier, body),
                )
                indexed += 1
            for relative in set(existing) - seen:
                row_id = existing[relative][0]
                connection.execute("DELETE FROM documents_fts WHERE rowid = ?", (row_id,))
                connection.execute("DELETE FROM documents WHERE id = ?", (row_id,))
                removed += 1
            connection.commit()
    finally:
        connection.close()
    return indexed, unchanged, removed


def _index_path(args: argparse.Namespace) -> Path:
    return args.db or default_index_path(args.docs_root, args.version)


@lru_cache(maxsize=4096)
def _cached_token_variants(token: str) -> tuple[str, ...]:
    lower = token.lower()
    variants = [token]
    if len(lower) > 4:
        if lower.endswith("ies"):
            variants.append(lower[:-3] + "y")
        elif lower.endswith("es"):
            variants.extend((lower[:-1], lower[:-2]))
        elif lower.endswith("ed"):
            variants.extend((lower[:-1], lower[:-2]))
        elif lower.endswith("ing"):
            stem = lower[:-3]
            variants.extend((stem, stem + "e"))
        elif lower.endswith("s") and not lower.endswith("ss"):
            variants.append(lower[:-1])
        if lower not in _TYPO_VOCAB:
            variants.extend(difflib.get_close_matches(lower, _TYPO_VOCAB, n=2, cutoff=0.78))
    return tuple(dict.fromkeys(variant for variant in variants if variant))


def _token_variants(token: str) -> list[str]:
    return list(_cached_token_variants(token))


def _query_terms(query: str) -> tuple[list[str], list[str], list[str]]:
    tokens = [
        token
        for token in TOKEN_RE.findall(query)
        if token.lower() not in STOP_WORDS
    ][:16]
    variants_by_token = [_token_variants(token) for token in tokens]
    expanded = list(dict.fromkeys(variant for variants in variants_by_token for variant in variants))
    camel_case_terms = [
        left + right[:1].upper() + right[1:]
        for left_variants, right_variants in zip(variants_by_token, variants_by_token[1:])
        for left in left_variants
        for right in right_variants
    ]
    return tokens, expanded, list(dict.fromkeys(camel_case_terms))


def _query_expression(query: str) -> tuple[str, list[str]]:
    _, expanded, camel_case_terms = _query_terms(query)
    unique = list(dict.fromkeys([*expanded, *camel_case_terms]))
    if not unique:
        return "", []
    return " OR ".join(f'"{token}"*' for token in unique), unique


def _normalize(value: str) -> str:
    return "".join(WORD_RE.findall(value)).lower()


def _matches_cue(query: str, patterns: tuple[str, ...]) -> bool:
    lower = query.lower()
    return any(re.search(pattern, lower) for pattern in patterns)


def has_rest_cue(query: str) -> bool:
    return _matches_cue(query, _REST_CUE_PATTERNS)


def has_property_cue(query: str) -> bool:
    lower = query.lower()
    if re.search(_PROPERTY_CUE_PATTERN, lower):
        return True
    if not re.search(_PROPERTY_PHRASE_PATTERN, lower):
        return False
    return not (
        _matches_cue(query, _UE_CUE_PATTERNS)
        or _matches_cue(query, _STRONG_SCHEMA_CUE_PATTERNS)
        or _matches_cue(query, _OOB_CUE_PATTERNS)
        or has_rest_cue(query)
    )


def infer_scope_intent(query: str) -> str | None:
    if has_property_cue(query) or has_rest_cue(query):
        return None
    if _matches_cue(query, _UE_CUE_PATTERNS):
        return "ue"
    if _matches_cue(query, _STRONG_SCHEMA_CUE_PATTERNS):
        return "schema"
    if _matches_cue(query, _OOB_CUE_PATTERNS):
        return "oob"
    if _matches_cue(query, _SOFT_SCHEMA_CUE_PATTERNS):
        return "schema"
    return None


def infer_query_intent(query: str) -> tuple[str | None, str | None]:
    if has_property_cue(query):
        return None, "property"
    if has_rest_cue(query):
        return None, "rest"
    return infer_scope_intent(query), None


def strip_scope_cues(query: str) -> str:
    text = query
    for pattern in (
        *_UE_CUE_PATTERNS,
        *_STRONG_SCHEMA_CUE_PATTERNS,
        *_SOFT_SCHEMA_CUE_PATTERNS,
        *_OOB_CUE_PATTERNS,
        *_REST_CUE_PATTERNS,
        _PROPERTY_PHRASE_PATTERN,
        _PROPERTY_CUE_PATTERN,
    ):
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


def _camel_parts(token: str) -> list[str]:
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", token)
    expanded = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", expanded)
    return [part for part in re.split(r"[^A-Za-z0-9]+", expanded) if part]


def identifier_tokens(value: str) -> list[str]:
    tokens: list[str] = []
    for chunk in re.findall(r"[A-Za-z0-9]+", value):
        tokens.extend(part.lower() for part in _camel_parts(chunk))
    return tokens


def _identifier_token_variants(token: str) -> set[str]:
    expanded: set[str] = set()
    for variant in _token_variants(token.lower()):
        lowered = variant.lower()
        expanded.add(lowered)
        expanded.update(_IDENTIFIER_SYNONYMS.get(lowered, ()))
    return expanded


def _identifier_query_tokens(query: str) -> list[str]:
    tokens: list[str] = []
    for chunk in re.findall(r"[A-Za-z0-9_$]+", query):
        tokens.extend(identifier_tokens(chunk))
    return list(
        dict.fromkeys(
            token
            for token in tokens
            if token not in STOP_WORDS and token not in _SCOPE_CUE_WORDS
        )
    )


def identifier_matches(query: str, identifier: str) -> bool:
    query_tokens = _identifier_query_tokens(query)
    if not query_tokens:
        return False
    identifier_set = set(identifier_tokens(identifier))
    if not identifier_set:
        return False
    return all(
        bool(_identifier_token_variants(token) & identifier_set)
        for token in query_tokens
    )


def identifier_match_quality(query: str, identifier: str) -> int:
    if not identifier_matches(query, identifier):
        return 1
    query_tokens = _identifier_query_tokens(query)
    identifier_tokens_list = identifier_tokens(identifier)
    if len(query_tokens) == len(identifier_tokens_list):
        return 0
    if "".join(query_tokens) == "".join(identifier_tokens_list):
        return 0
    return 1


def is_exact_identifier(query: str, identifier: str) -> bool:
    normalized_query = _normalize(query)
    normalized_identifier = _normalize(identifier)
    if not normalized_query or not normalized_identifier:
        return False
    if normalized_query == normalized_identifier:
        return True
    raw_tokens = [
        token for token in TOKEN_RE.findall(query)
        if token.lower() not in STOP_WORDS
    ]
    return (
        len(raw_tokens) == 1
        and _normalize(raw_tokens[0]) == normalized_identifier
    )


def format_result_label(result: SearchResult) -> str:
    if result.kind == "api":
        tags = {
            "oob": "API·OOB",
            "ue": "API·UE",
            "schema": "SCHEMA",
            "other": "API·OTHER",
        }
        tag = tags.get(result.api_scope, "API")
    else:
        tag = result.kind.upper()
    package = f" — {result.package}" if result.package else ""
    return f"[{tag}] {result.identifier}{package}"


def _snippet(body: str, terms: list[str], maximum: int = 320) -> str:
    normalized_terms = [_normalize(term) for term in terms]
    for sentence in re.split(r"(?<=[.!?])\s+", body):
        normalized = _normalize(sentence)
        if any(term and term in normalized for term in normalized_terms):
            excerpt = sentence.strip()
            if len(excerpt) > maximum:
                excerpt = excerpt[:maximum - 1].rsplit(" ", 1)[0] + "…"
            return excerpt
    excerpt = body.strip()
    if len(excerpt) > maximum:
        excerpt = excerpt[:maximum - 1].rsplit(" ", 1)[0] + "…"
    return excerpt


def _search_detailed(
    db_path: Path,
    query: str,
    kinds: list[str],
    limit: int = 8,
    candidate_limit: int = 40,
    scope: str = "auto",
    explicit_kinds: bool = False,
) -> tuple[list[SearchResult], str | None, str, list[str]]:
    if scope not in SCOPES:
        raise ValueError(f"Unknown scope {scope!r}; choose from {', '.join(SCOPES)}.")
    effective_kinds = list(dict.fromkeys(kind for kind in kinds if kind in KINDS))
    if not effective_kinds:
        return [], None, scope, []
    property_intent = False
    if (
        scope in ("auto", "all")
        and not explicit_kinds
        and "property" in effective_kinds
        and has_property_cue(query)
    ):
        effective_kinds = ["property"]
        property_intent = True
    rest_intent = False
    if (
        not property_intent
        and scope in ("auto", "all")
        and not explicit_kinds
        and "rest" in effective_kinds
        and has_rest_cue(query)
    ):
        effective_kinds = ["rest"]
        rest_intent = True
    inferred_scope = None
    if (
        scope == "auto"
        and not property_intent
        and not rest_intent
        and "api" in effective_kinds
    ):
        inferred_scope = infer_scope_intent(query)
    hard_scope = None
    if scope in ("oob", "ue", "schema"):
        hard_scope = scope
    elif inferred_scope:
        hard_scope = inferred_scope
    search_query = query
    if rest_intent or (scope != "all" and "api" in effective_kinds):
        stripped = strip_scope_cues(query)
        if stripped and _query_expression(stripped)[0]:
            search_query = stripped
    expression, terms = _query_expression(search_query)
    if not expression:
        expression, terms = _query_expression(query)
    if not expression:
        return [], None, scope, effective_kinds

    original_tokens, token_terms, camel_terms = _query_terms(query)
    identifier_terms = list(
        dict.fromkeys(
            [
                *original_tokens,
                *(variant for variant in token_terms if variant != variant.lower()),
                *camel_terms,
            ]
        )
    )
    nav_placeholders = ",".join("?" for _ in NAV_API_PATHS)

    def _conditions(
        kind_list: list[str],
        scope_filter: str | None,
    ) -> tuple[str, list[Any]]:
        placeholders = ",".join("?" for _ in kind_list)
        clauses = [f"d.kind IN ({placeholders})", f"d.path NOT IN ({nav_placeholders})"]
        params: list[Any] = [*kind_list, *NAV_API_PATHS]
        if scope_filter:
            if scope_filter == "other":
                clauses.append("(d.api_scope = 'other' OR d.api_scope = '')")
            else:
                clauses.append("d.api_scope = ?")
                params.append(scope_filter)
        return " AND ".join(clauses), params

    connection = _connect(db_path)
    try:
        def _run(scope_filter: str | None, preference_mode: str) -> list[SearchResult]:
            rows: list[tuple[Any, ...]] = []

            def add_fts(kind_list: list[str], scope_override: str | None) -> None:
                where, params = _conditions(kind_list, scope_override)
                fetched = connection.execute(
                    f"""
                    SELECT d.id, d.kind, d.path, d.title, d.identifier, d.body,
                           bm25(documents_fts, 5.0, 8.0, 1.0) AS score,
                           d.package, d.api_scope
                    FROM documents_fts
                    JOIN documents d ON d.id = documents_fts.rowid
                    WHERE documents_fts MATCH ? AND {where}
                    ORDER BY score
                    LIMIT ?
                    """,
                    (expression, *params, max(1, candidate_limit)),
                ).fetchall()
                rows.extend(fetched)

            if scope_filter:
                add_fts(effective_kinds, scope_filter)
            elif preference_mode == "auto" and "api" in effective_kinds:
                for api_scope in ("oob", "ue", "other", "schema"):
                    add_fts(["api"], api_scope)
                non_api = [kind for kind in effective_kinds if kind != "api"]
                if non_api:
                    add_fts(non_api, None)
            else:
                add_fts(effective_kinds, None)

            known_ids = {row[0] for row in rows}
            where_all, params_all = _conditions(effective_kinds, scope_filter)
            if identifier_terms:
                id_placeholders = ",".join("?" for _ in identifier_terms)
                direct_matches = connection.execute(
                    f"""
                    SELECT d.id, d.kind, d.path, d.title, d.identifier, d.body,
                           0.0, d.package, d.api_scope
                    FROM documents d
                    WHERE lower(d.identifier) IN ({id_placeholders}) AND {where_all}
                    """,
                    (*[term.lower() for term in identifier_terms], *params_all),
                ).fetchall()
                for row in direct_matches:
                    if row[0] not in known_ids:
                        rows.append(row)
                        known_ids.add(row[0])

            if _identifier_query_tokens(query):
                scanned = connection.execute(
                    f"SELECT d.id, d.identifier FROM documents d WHERE {where_all}",
                    params_all,
                ).fetchall()
                matched: list[tuple[int, int, str, int]] = []
                for row_id, identifier in scanned:
                    if row_id in known_ids:
                        continue
                    exact_flag = is_exact_identifier(query, identifier)
                    if exact_flag or identifier_matches(query, identifier):
                        matched.append(
                            (
                                0 if exact_flag else 1,
                                len(identifier),
                                identifier.lower(),
                                row_id,
                            )
                        )
                matched.sort()
                cap = max(candidate_limit * 4, 100)
                matched_ids = [item[3] for item in matched[:cap]]
                for start in range(0, len(matched_ids), 500):
                    chunk = matched_ids[start:start + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    fetched = connection.execute(
                        f"""
                        SELECT d.id, d.kind, d.path, d.title, d.identifier, d.body,
                               0.0, d.package, d.api_scope
                        FROM documents d
                        WHERE d.id IN ({placeholders})
                        """,
                        chunk,
                    ).fetchall()
                    rows.extend(fetched)
                    known_ids.update(row[0] for row in fetched)

            results: list[SearchResult] = []
            for row in rows:
                identifier = row[4]
                exact = is_exact_identifier(query, identifier)
                identifier_match = exact or identifier_matches(query, identifier)
                results.append(
                    SearchResult(
                        row_id=row[0],
                        kind=row[1],
                        path=row[2],
                        title=row[3],
                        identifier=identifier,
                        body=row[5],
                        bm25=float(row[6]),
                        exact=exact,
                        identifier_match=identifier_match,
                        package=row[7] or "",
                        api_scope=row[8] or "",
                    )
                )

            def scope_priority(result: SearchResult) -> int:
                if preference_mode == "all":
                    return 0
                if result.kind != "api":
                    return 0
                return API_SCOPE_PRIORITY.get(result.api_scope, 2)

            def _is_deprecated_result(result: SearchResult) -> bool:
                if result.kind != "api":
                    return False
                head = result.body[:240].lstrip()
                return head.startswith("Deprecated.") or "Deprecated. Replaced by " in head

            results.sort(
                key=lambda result: (
                    not result.exact,
                    not result.identifier_match,
                    scope_priority(result),
                    KIND_PRIORITY.get(result.kind, 3),
                    _is_deprecated_result(result),
                    identifier_match_quality(query, result.identifier),
                    result.bm25,
                    result.identifier.lower(),
                    result.path,
                )
            )
            return results[:limit]

        if hard_scope:
            results = _run(hard_scope, "all")
            if results:
                return results, None, hard_scope, effective_kinds
            fallback_preference = "auto" if scope == "auto" else "all"
            broader = _run(None, fallback_preference)
            inferred_label = (
                "inferred " if scope == "auto" and hard_scope == inferred_scope else ""
            )
            warning = (
                f"No results in {inferred_label}scope '{hard_scope}'; showing broader "
                f"{'auto-ranked' if fallback_preference == 'auto' else 'all-scope'} results."
            )
            return broader, warning, fallback_preference, effective_kinds

        preference = "auto" if scope == "auto" else "all"
        return _run(None, preference), None, preference, effective_kinds
    finally:
        connection.close()


def search(
    db_path: Path,
    query: str,
    kinds: list[str],
    limit: int = 8,
    candidate_limit: int = 40,
    scope: str = "auto",
    explicit_kinds: bool = False,
) -> list[SearchResult]:
    results, _, _, _ = _search_detailed(
        db_path,
        query,
        kinds,
        limit=limit,
        candidate_limit=candidate_limit,
        scope=scope,
        explicit_kinds=explicit_kinds,
    )
    return results


def _is_wsl() -> bool:
    if os.environ.get("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/sys/kernel/osrelease").read_text().lower()
    except OSError:
        return False


def _wsl_gateway_ip() -> str | None:
    if not _is_wsl():
        return None
    try:
        routes = subprocess.run(
            ["ip", "route", "show", "default"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    for route in routes:
        match = re.search(r"\bdefault\s+via\s+([0-9.]+)", route)
        if match:
            return match.group(1)
    return None


def _normalize_endpoint(endpoint: str) -> str:
    value = endpoint.strip()
    if "://" not in value:
        value = "http://" + value
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Model endpoint must be an HTTP(S) URL with a hostname.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Credentials, query strings, and fragments are not allowed in the model URL.")
    return value.rstrip("/")


def _validate_local_endpoint(endpoint: str, gateway_ip: str | None = None) -> str:
    normalized = _normalize_endpoint(endpoint)
    parsed = urllib.parse.urlparse(normalized)
    if parsed.scheme != "http":
        raise ValueError("The local provider requires HTTP on localhost or the WSL host gateway.")
    host = (parsed.hostname or "").lower()
    allowed = host in {"localhost", "localhost.localdomain"}
    if not allowed:
        try:
            address = ipaddress.ip_address(host)
            allowed = address.is_loopback or (gateway_ip is not None and str(address) == gateway_ip)
        except ValueError:
            allowed = False
    if not allowed:
        raise ValueError(
            f"Refusing non-local endpoint {host!r}; use --provider remote or --provider sarvam "
            "for remote HTTPS services."
        )
    path = parsed.path.rstrip("/")
    if path.endswith("/v1/systemone"):
        return normalized
    if path.endswith("/v1"):
        return normalized + "/systemone"
    return normalized + "/v1/systemone"


def resolve_model_endpoints(explicit: str | None = None) -> list[str]:
    gateway = _wsl_gateway_ip()
    configured = [
        explicit,
        os.environ.get("STERLING_MODEL_ENDPOINT"),
        os.environ.get("OLLAMA_HOST"),
        "http://127.0.0.1:11434",
        f"http://{gateway}:11434" if gateway else None,
    ]
    endpoints: list[str] = []
    for item in configured:
        if not item:
            continue
        endpoint = _validate_local_endpoint(item, gateway)
        if endpoint not in endpoints:
            endpoints.append(endpoint)
    return endpoints


def _system_one_endpoint(endpoint: str, provider: str, gateway: str | None = None) -> str:
    if provider == "local":
        return _validate_local_endpoint(endpoint, gateway)
    if provider == "sarvam" and "://" not in endpoint.strip():
        endpoint = "https://" + endpoint.strip()
    normalized = _normalize_endpoint(endpoint)
    parsed = urllib.parse.urlparse(normalized)
    if provider == "sarvam" and parsed.scheme != "https":
        raise ValueError("Sarvam endpoints must use HTTPS.")
    if parsed.scheme == "http":
        return _validate_local_endpoint(
            normalized,
            gateway if gateway is not None else _wsl_gateway_ip(),
        )
    path = parsed.path.rstrip("/")
    if path.endswith("/systemone"):
        return normalized
    if provider == "sarvam":
        path = (path or "/v2") + "/systemone"
    else:
        path = (path or "/v1") + "/systemone"
    return urllib.parse.urlunparse(parsed._replace(path=path))


def model_for_provider(provider: str, requested: str | None) -> str | None:
    if requested:
        return requested
    if provider == "local":
        return DEFAULT_MODEL
    if provider == "sarvam":
        return DEFAULT_SARVAM_MODEL
    return os.environ.get("STERLING_MODEL")


def resolve_provider_config(
    provider: str,
    endpoint: str | None,
    model: str | None,
    api_key_env: str | None,
) -> tuple[list[str], str, dict[str, str], float]:
    if provider not in {"local", "sarvam", "remote"}:
        raise ProviderConfigurationError(f"Unknown provider: {provider}")
    resolved_model = model_for_provider(provider, model)
    if not resolved_model:
        raise ProviderConfigurationError(
            "Remote provider needs --model or the STERLING_MODEL environment variable."
        )
    if provider == "local":
        endpoints = resolve_model_endpoints(endpoint)
        return endpoints, resolved_model, {}, 180.0
    if provider == "sarvam":
        configured_endpoint = endpoint or DEFAULT_SARVAM_ENDPOINT
        key_env = api_key_env or "SARVAM_API_KEY"
        api_key = os.environ.get(key_env)
        if not api_key:
            raise ProviderConfigurationError(
                f"Sarvam ranking requires an API key in environment variable {key_env}."
            )
        return (
            [_system_one_endpoint(configured_endpoint, provider)],
            resolved_model,
            {"api-subscription-key": api_key},
            60.0,
        )
    configured_endpoint = endpoint or os.environ.get(DEFAULT_REMOTE_ENDPOINT_ENV)
    if not configured_endpoint:
        raise ProviderConfigurationError(
            "Remote provider needs --model-endpoint or the STERLING_MODEL_ENDPOINT environment variable."
        )
    key_env = api_key_env or "STERLING_MODEL_API_KEY"
    api_key = os.environ.get(key_env)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    return (
        [_system_one_endpoint(configured_endpoint, provider, _wsl_gateway_ip())],
        resolved_model,
        headers,
        60.0,
    )


def _http_error_message(error: urllib.error.HTTPError, api_key: str | None) -> str:
    try:
        body = json.loads(error.read(4096).decode("utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        body = {}
    finally:
        error.close()
    if not isinstance(body, dict):
        body = {}
    nested = body.get("error")
    details = nested if isinstance(nested, dict) else {}
    message = str(
        details.get("message")
        or body.get("message")
        or (nested if isinstance(nested, str) else None)
        or error.reason
        or "request failed"
    )
    if api_key:
        message = message.replace(api_key, "[redacted]")
    parts = [f"HTTP {error.code}: {message}"]
    code = details.get("code") or body.get("code")
    request_id = details.get("request_id") or body.get("request_id")
    if code:
        parts.append(f"code {code}")
    if request_id:
        parts.append(f"request {request_id}")
    formatted = (
        " (".join([parts[0], ", ".join(parts[1:]) + ")"])
        if len(parts) > 1
        else parts[0]
    )
    return formatted.replace(api_key, "[redacted]") if api_key else formatted


def rerank(
    results: list[SearchResult],
    query: str,
    endpoint: str | None,
    model: str | None,
    timeout: float | None = None,
    shortlist: int = 10,
    provider: str = "local",
    api_key_env: str | None = None,
) -> tuple[list[SearchResult], ModelRanking]:
    endpoints, resolved_model, auth_headers, provider_timeout = resolve_provider_config(
        provider, endpoint, model, api_key_env
    )
    timeout = timeout or provider_timeout
    selected = results[:shortlist]
    if len(selected) < 2:
        raise ValueError("System One choice reranking needs at least two retrieved candidates.")
    _, terms = _query_expression(query)
    candidate_keys = {result.row_id: f"c{index}" for index, result in enumerate(selected, 1)}
    candidate_state = [
        {
            "key": candidate_keys[result.row_id],
            "kind": result.kind,
            "identifier": result.identifier[:160],
            "source": result.path[:180],
        }
        for result in selected
    ]
    criteria = {
        candidate_keys[result.row_id]: (
            f"[{result.kind.upper()}] {result.identifier[:160]}; {result.path[:180]}; "
            f"{_snippet(result.body, terms, maximum=260)}"
        )
        for result in selected
    }
    request_body = {
        "model": resolved_model,
        "state": {
            "question": query[:1000],
            "candidates": candidate_state,
        },
        "questions": {
            "best_candidate": {
                "type": "choice",
                "instructions": (
                    "Which candidate is most directly useful for answering the user's documentation "
                    "question? Judge only the supplied candidate list and descriptions. Choose the most "
                    "specific match. Do not invent identifiers or facts."
                ),
                "criteria": criteria,
            }
        },
    }
    request_bytes = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
    if len(request_bytes) >= 60 * 1024:
        raise ValueError("System One candidate request exceeds the 60 KiB safety limit.")

    started = time.monotonic()
    errors: list[str] = []
    payload: dict[str, Any] | None = None
    used_model = resolved_model
    api_key = auth_headers.get("api-subscription-key")
    authorization = auth_headers.get("Authorization", "")
    if not api_key and authorization.startswith("Bearer "):
        api_key = authorization[len("Bearer "):]
    for url in endpoints:
        request = urllib.request.Request(
            url,
            data=request_bytes,
            headers={"Content-Type": "application/json", **auth_headers},
            method="POST",
        )
        try:
            if provider == "local":
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                response_context = opener.open(request, timeout=timeout)
            else:
                response_context = urllib.request.urlopen(request, timeout=timeout)
            with response_context as response:
                decoded = json.loads(response.read().decode("utf-8"))
            if not isinstance(decoded, dict):
                raise ValueError("System One returned a non-object response.")
            payload = decoded
            used_model = str(decoded.get("model") or resolved_model)
            break
        except urllib.error.HTTPError as error:
            message = _http_error_message(error, api_key)
            if provider != "local":
                raise ModelUnavailableError(message) from None
            errors.append(f"{url}: {message}")
        except (
            OSError,
            urllib.error.URLError,
            TimeoutError,
            ValueError,
            json.JSONDecodeError,
        ) as error:
            message = str(error)
            if api_key:
                message = message.replace(api_key, "[redacted]")
            if provider != "local":
                raise ModelUnavailableError(message) from None
            errors.append(f"{url}: {message}")
    if payload is None:
        raise ModelUnavailableError("; ".join(errors) or "No local Ollama endpoint is configured.")

    answers = payload.get("answers")
    answer = answers.get("best_candidate") if isinstance(answers, dict) else None
    if not isinstance(answer, dict) or answer.get("type") != "choice":
        raise ValueError("System One response is missing a choice answer.")
    probabilities = answer.get("probabilities")
    valid_keys = set(criteria)
    if not isinstance(probabilities, dict) or not probabilities:
        raise ValueError("System One response is missing candidate probabilities.")
    scores_by_key: dict[str, float] = {}
    for key, value in probabilities.items():
        if key not in valid_keys:
            raise ValueError(f"System One returned an unknown candidate key: {key!r}.")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not 0 <= value <= 1
        ):
            raise ValueError(f"System One returned an invalid probability for {key!r}.")
        scores_by_key[key] = float(value)
    choice = answer.get("choice")
    if choice not in valid_keys:
        raise ValueError(f"System One selected an unknown candidate: {choice!r}.")
    confidence = answer.get("confidence")
    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not 0 <= confidence <= 1
    ):
        raise ValueError("System One response has an invalid confidence value.")
    id_by_key = {key: row_id for row_id, key in candidate_keys.items()}
    scores = {
        id_by_key[key]: probability for key, probability in scores_by_key.items()
    }
    updated = [
        SearchResult(
            result.row_id,
            result.kind,
            result.path,
            result.title,
            result.identifier,
            result.body,
            result.bm25,
            result.exact,
            scores.get(result.row_id),
            result.identifier_match,
            result.package,
            result.api_scope,
        )
        for result in results
    ]
    updated.sort(
        key=lambda result: (
            result.relevance is None,
            -(result.relevance if result.relevance is not None else 0),
            not result.exact,
            result.bm25,
        )
    )
    selected_result = next(result for result in selected if result.row_id == id_by_key[choice])
    ranking = ModelRanking(
        model=used_model,
        selected_identifier=selected_result.identifier,
        confidence=float(confidence),
        latency_ms=round((time.monotonic() - started) * 1000),
        response=payload,
    )
    return updated, ranking


def run_search(
    db_path: Path,
    query: str,
    kinds: list[str],
    limit: int,
    use_ai: bool,
    endpoint: str | None,
    model: str | None,
    on_status: Any = None,
    provider: str = "local",
    api_key_env: str | None = None,
    scope: str = "auto",
    explicit_kinds: bool = False,
) -> SearchOutcome:
    candidates, scope_warning, scope_used, effective_kinds = _search_detailed(
        db_path,
        query,
        kinds,
        limit=max(limit, 10) if use_ai else limit,
        scope=scope,
        explicit_kinds=explicit_kinds,
    )
    kind_tuple = tuple(effective_kinds)
    if not use_ai or not candidates:
        return SearchOutcome(
            candidates[:limit],
            warning=scope_warning,
            scope_used=scope_used,
            effective_kinds=kind_tuple,
        )
    if len(candidates) < 2:
        warning = "Need at least two candidates for AI ranking."
        if scope_warning:
            warning = f"{scope_warning} {warning}"
        return SearchOutcome(
            candidates[:limit],
            warning=warning,
            scope_used=scope_used,
            effective_kinds=kind_tuple,
        )
    resolved_model = model_for_provider(provider, model) or "(model not configured)"
    if on_status:
        if provider == "local":
            on_status(f"Ranking with {resolved_model}…")
        else:
            endpoint_text = provider_endpoint_label(provider, endpoint)
            on_status(
                f"Cloud ranking via {provider} ({resolved_model}); sending query + "
                f"up to 10 candidate excerpts to {endpoint_text}…"
            )
    try:
        ranked, metadata = rerank(
            candidates,
            query,
            endpoint,
            model,
            provider=provider,
            api_key_env=api_key_env,
        )
        return SearchOutcome(
            ranked[:limit],
            ranking=metadata,
            warning=scope_warning,
            scope_used=scope_used,
            effective_kinds=kind_tuple,
        )
    except (
        OSError,
        urllib.error.URLError,
        TimeoutError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        json.JSONDecodeError,
    ) as error:
        warning = f"AI ranking unavailable; showing lexical results: {error}"
        if scope_warning:
            warning = f"{scope_warning} {warning}"
        return SearchOutcome(
            candidates[:limit],
            warning=warning,
            scope_used=scope_used,
            effective_kinds=kind_tuple,
        )


def provider_endpoint_label(provider: str, endpoint: str | None) -> str:
    if provider == "sarvam":
        value = endpoint or DEFAULT_SARVAM_ENDPOINT
    elif provider == "remote":
        value = endpoint or os.environ.get(DEFAULT_REMOTE_ENDPOINT_ENV) or "(endpoint missing)"
    else:
        return "local Ollama"
    parsed = urllib.parse.urlparse(value if "://" in value else "https://" + value)
    return f"{parsed.hostname or value}{parsed.path}"


def _add_provider_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", choices=("local", "sarvam", "remote"), default="local")
    parser.add_argument("--model", default=None, help="Model name (provider default when omitted)")
    parser.add_argument("--model-endpoint", default=None, help="System One endpoint or base URL")
    parser.add_argument(
        "--api-key-env",
        default=None,
        help="Environment variable containing the provider key; the key is never read from CLI arguments",
    )


def _add_common_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--docs-root", type=Path, default=DEFAULT_DOCS_ROOT)
    parser.add_argument("--version", "--fix-pack", dest="version", help="Source documentation version/fix pack")
    parser.add_argument("--db", type=Path, help="Override the source-specific index path")
    parser.add_argument(
        "--kind",
        nargs="+",
        choices=KINDS,
        default=None,
        help="Document kinds to search/index (default: api rest property)",
    )


def _add_scope_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scope",
        choices=SCOPES,
        default="auto",
        help=(
            "API scope: auto (infer from the query), oob (out-of-box Java APIs), "
            "ue (user exits), schema (XSD/XML/JSON), or all (no scope preference)"
        ),
    )


def _print_results(results: list[SearchResult], query: str) -> None:
    if not results:
        print("No matching documents. Try different terms or index another documentation kind.")
        return
    _, terms = _query_expression(query)
    for number, result in enumerate(results, start=1):
        exact = " exact-identifier" if result.exact else ""
        if result.identifier_match and not result.exact:
            exact = " identifier-match"
        print(f"{number}. {format_result_label(result)}{exact}")
        print(f"   source: {result.path}")
        score = f"BM25={result.bm25:.4f} (lower is better)"
        if result.relevance is not None:
            score += f" | System One choice probability={result.relevance:.4f}"
        print(f"   score: {score}")
        print(f"   {_snippet(result.body, terms)}")


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["tui"]
    parser = argparse.ArgumentParser(
        prog="sterling-search",
        description="Search local Sterling OMS API and documentation files.",
    )
    subparsers = parser.add_subparsers(dest="command")
    index_parser = subparsers.add_parser("index", help="Build or incrementally update the local index")
    _add_common_options(index_parser)
    index_parser.add_argument("--rebuild", action="store_true", help="Discard and recreate this source index")
    search_parser = subparsers.add_parser("search", help="Search indexed documentation")
    _add_common_options(search_parser)
    search_parser.add_argument("query")
    search_parser.add_argument("--limit", type=int, default=8)
    search_parser.add_argument("--rerank", dest="no_rerank", action="store_false",
                               help="Force AI reranking (the default)")
    search_parser.add_argument("--no-rerank", "--lexical", dest="no_rerank", action="store_true",
                               help="Use lexical search only")
    search_parser.set_defaults(no_rerank=False)
    _add_scope_option(search_parser)
    _add_provider_options(search_parser)
    tui_parser = subparsers.add_parser("tui", help="Open the interactive terminal interface")
    _add_common_options(tui_parser)
    tui_parser.add_argument("--limit", type=int, default=8)
    _add_provider_options(tui_parser)
    tui_parser.add_argument("--no-rerank", "--lexical", dest="no_rerank", action="store_true",
                            help="Start in lexical-only mode")
    _add_scope_option(tui_parser)

    args = parser.parse_args(argv)
    args.kind_explicit = args.kind is not None
    args.kind = list(args.kind) if args.kind is not None else list(DEFAULT_KINDS)
    if args.command in (None, "tui"):
        from .tui import run_tui

        return run_tui(args)
    if args.command == "index":
        db_path = _index_path(args)
        try:
            if args.rebuild:
                _rebuild_index(db_path, args.docs_root)
            indexed, unchanged, removed = index_corpus(
                db_path, args.docs_root, args.kind, args.version
            )
        except (OSError, sqlite3.Error, ValueError) as error:
            print(f"Index error: {error}", file=sys.stderr)
            return 2
        print(
            f"Index updated: {indexed} added/changed, {unchanged} unchanged, "
            f"{removed} removed (source: {args.docs_root.resolve()}, "
            f"version: {args.version or 'unversioned'}, index: {db_path})"
        )
        return 0
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    db_path = _index_path(args)
    try:
        _assert_index_outside_docs(db_path, args.docs_root)
        _validate_index_source(db_path, args.docs_root, args.version)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Search error: {error}", file=sys.stderr)
        return 2
    if not args.no_rerank and args.provider in {"sarvam", "remote"}:
        print(
            f"Cloud reranking selected ({args.provider}); when configured, the query and up to "
            f"10 shortlisted excerpts will be sent to {provider_endpoint_label(args.provider, args.model_endpoint)}.",
            file=sys.stderr,
        )
    outcome = run_search(
        db_path,
        args.query,
        args.kind,
        args.limit,
        not args.no_rerank,
        args.model_endpoint,
        args.model,
        provider=args.provider,
        api_key_env=args.api_key_env,
        scope=args.scope,
        explicit_kinds=args.kind_explicit,
    )
    if outcome.warning:
        print(outcome.warning, file=sys.stderr)
    if outcome.ranking:
        print(
            f"System One: {outcome.ranking.model} selected "
            f"{outcome.ranking.selected_identifier!r} "
            f"(confidence {outcome.ranking.confidence:.3f}, "
            f"{outcome.ranking.latency_ms} ms)"
        )
    _print_results(outcome.results, args.query)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
