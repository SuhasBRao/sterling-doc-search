from __future__ import annotations

import subprocess
import urllib.parse
from pathlib import Path
from typing import Any

from .__main__ import (
    ModelRanking,
    SearchOutcome,
    SearchResult,
    _assert_index_outside_docs,
    _index_path,
    model_for_provider,
    _snippet,
    _validate_index_source,
    run_search,
)

curses: Any = None


def _add(window: Any, y: int, x: int, text: str, width: int, attr: int = 0) -> None:
    if width <= 0 or y < 0:
        return
    try:
        window.addnstr(y, x, text.replace("\n", " "), width, attr)
    except curses.error:
        pass


def _wrap(text: str, width: int) -> list[str]:
    if width <= 0:
        return []
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        if len(current) + len(word) + bool(current) <= width:
            current = f"{current} {word}".strip()
        else:
            if current:
                lines.append(current)
            while len(word) > width:
                lines.append(word[:width])
                word = word[width:]
            current = word
    if current:
        lines.append(current)
    return lines


def _open_source(docs_root: Path, relative_path: str) -> None:
    base_path, separator, fragment = relative_path.partition("#")
    source = (docs_root / base_path).resolve()
    root = docs_root.resolve()
    try:
        source.relative_to(root)
    except ValueError as error:
        raise ValueError("Selected document path escapes the configured docs root.") from error
    if not source.is_file():
        raise FileNotFoundError(f"Source document is missing: {source}")
    source_url = source.as_uri()
    if separator:
        source_url += "#" + urllib.parse.quote(
            urllib.parse.unquote(fragment),
            safe="[]_.-",
        )
    try:
        subprocess.run(["wslview", source_url], check=True, timeout=5)
        return
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        win_path = subprocess.run(
            ["wslpath", "-w", str(source)],
            check=True,
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        target = win_path
        if separator:
            target = "file:///" + urllib.parse.quote(
                win_path.replace("\\", "/"),
                safe="/:[]_.-",
            ) + "#" + urllib.parse.quote(
                urllib.parse.unquote(fragment),
                safe="[]_.-",
            )
        subprocess.Popen(["cmd.exe", "/c", "start", "", target])
        return
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(
            "Could not open a browser. Install wslview or ensure cmd.exe/wslpath are available."
        ) from error


def _draw(
    window: Any,
    docs_root: Path,
    version: str | None,
    query: str,
    status: str,
    db_path: Path,
    results: list[SearchResult],
    selected: int,
    detail_scroll: int,
    use_ai: bool,
    model: str,
    provider: str,
) -> None:
    window.erase()
    height, width = window.getmaxyx()
    if height < 8 or width < 40:
        _add(window, 0, 0, "Terminal too small (need 40x8). Resize, q to quit.", width)
        window.refresh()
        return
    header = (
        f"Sterling Search | {docs_root} | {version or 'unversioned'} | "
        f"index: {db_path.name}"
    )
    _add(window, 0, 0, header, width, curses.A_BOLD)
    _add(window, 1, 0, f"Query: {query}_", width, curses.A_REVERSE)
    if not use_ai:
        model_state = "AI: off (lexical)"
    elif provider == "local":
        model_state = f"AI: {model} (local)"
    else:
        model_state = f"AI: {model} (cloud: {provider})"
    _add(window, 2, 0, f"{status}  |  {model_state}", width)
    list_height = max(2, (height - 6) // 2)
    _add(window, 3, 0, "Results  (j/k or arrows; a: AI toggle; /: query)", width, curses.A_BOLD)
    first_visible = max(0, min(selected - list_height + 1, max(0, len(results) - list_height)))
    for row_index in range(list_height):
        result_index = first_visible + row_index
        if result_index >= len(results):
            break
        result = results[result_index]
        score = f" {result.relevance:.3f}" if result.relevance is not None else ""
        marker = ">" if result_index == selected else " "
        exact = "*" if result.exact else ("~" if result.identifier_match else "")
        line = f"{marker} {result_index + 1}. [{result.kind}] {result.identifier}{exact}{score}"
        attr = curses.A_REVERSE if result_index == selected else 0
        _add(window, 4 + row_index, 0, line, width, attr)
    detail_start = 4 + list_height
    if detail_start < height - 2:
        _add(window, detail_start, 0, "Selected document", width, curses.A_BOLD)
        if results and 0 <= selected < len(results):
            result = results[selected]
            body_lines = [
                f"Kind: {result.kind} | Identifier: {result.identifier}",
                f"Source: {result.path}",
                f"BM25: {result.bm25:.5f} (lower is better)"
                + (
                    f" | System One: {result.relevance:.4f}"
                    if result.relevance is not None
                    else ""
                ),
                "Excerpt: " + _snippet(result.body, [], maximum=width * max(3, height)),
                "Open: press o | Scroll detail: [ and ]",
            ]
            wrapped = [
                segment
                for line in body_lines
                for segment in (_wrap(line, width) or [""])
            ]
            for offset, line in enumerate(wrapped[detail_scroll:]):
                y = detail_start + 1 + offset
                if y >= height - 1:
                    break
                _add(window, y, 0, line, width)
    _add(
        window,
        height - 1,
        0,
        "Enter: search  /: edit query  r: rerun  a: toggle AI  o: browser  q: quit",
        width,
        curses.A_REVERSE,
    )
    window.refresh()


def _run_tui(stdscr: Any, args: Any) -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    try:
        curses.set_escdelay(25)
    except AttributeError:
        pass
    docs_root = args.docs_root
    db_path = _index_path(args)
    provider = args.provider
    model = model_for_provider(provider, args.model) or "(model required)"
    query = ""
    status = "Ready; type a query then press Enter."
    results: list[SearchResult] = []
    selected = 0
    detail_scroll = 0
    use_ai = not args.no_rerank
    running = True

    def redraw() -> None:
        _draw(
            stdscr,
            docs_root,
            args.version,
            query,
            status,
            db_path,
            results,
            selected,
            detail_scroll,
            use_ai,
            model,
            provider,
        )

    def do_search() -> None:
        nonlocal results, selected, detail_scroll, status
        if not query.strip():
            status = "Enter a search question first."
            return
        try:
            _assert_index_outside_docs(db_path, docs_root)
            _validate_index_source(db_path, docs_root, args.version)
            status = "Searching local index…"
            redraw()

            def on_status(message: str) -> None:
                nonlocal status
                status = message
                redraw()

            outcome: SearchOutcome = run_search(
                db_path,
                query,
                args.kind,
                args.limit,
                use_ai,
                args.model_endpoint,
                args.model,
                on_status,
                provider,
                args.api_key_env,
            )
            results = outcome.results
            selected = 0
            detail_scroll = 0
            if outcome.ranking:
                ranking: ModelRanking = outcome.ranking
                status = (
                    f"System One: {ranking.model} chose {ranking.selected_identifier} "
                    f"(confidence {ranking.confidence:.3f}; {ranking.latency_ms} ms)"
                )
            elif outcome.warning:
                status = outcome.warning
            else:
                status = f"{len(results)} lexical result(s)"
        except Exception as error:
            status = f"Search failed: {error}"

    redraw()
    while running:
        key = stdscr.get_wch()
        if key in ("q", "Q"):
            running = False
        elif key in ("j", curses.KEY_DOWN):
            selected = min(max(0, len(results) - 1), selected + 1)
            detail_scroll = 0
        elif key in ("k", curses.KEY_UP):
            selected = max(0, selected - 1)
            detail_scroll = 0
        elif key in ("]", curses.KEY_NPAGE):
            detail_scroll += 1
        elif key in ("[", curses.KEY_PPAGE):
            detail_scroll = max(0, detail_scroll - 1)
        elif key in ("a", "A"):
            use_ai = not use_ai
            status = "AI ranking enabled." if use_ai else "Lexical-only search enabled."
            if query.strip():
                do_search()
        elif key in ("r", "R"):
            do_search()
        elif key in ("/",):
            query = _edit_query(
                stdscr,
                docs_root,
                args.version,
                db_path,
                query,
                results,
                selected,
                detail_scroll,
                use_ai,
                model,
                provider,
            )
            if query:
                do_search()
        elif key in ("\n", "\r", curses.KEY_ENTER):
            do_search()
        elif key in ("o", "O") and results:
            try:
                _open_source(docs_root, results[selected].path)
                status = f"Opened {results[selected].path}"
            except (OSError, RuntimeError, ValueError) as error:
                status = str(error)
        elif key == curses.KEY_RESIZE:
            pass
        redraw()


def _edit_query(
    stdscr: Any,
    docs_root: Path,
    version: str | None,
    db_path: Path,
    query: str,
    results: list[SearchResult],
    selected: int,
    detail_scroll: int,
    use_ai: bool,
    model: str,
    provider: str,
) -> str:
    buffer = list(query)
    curses.curs_set(1)
    try:
        while True:
            rendered = "".join(buffer)
            _draw(
                stdscr,
                docs_root,
                version,
                rendered,
                "Type query; Enter searches; Esc cancels.",
                db_path,
                results,
                selected,
                detail_scroll,
                use_ai,
                model,
                provider,
            )
            key = stdscr.get_wch()
            if key in ("\n", "\r", curses.KEY_ENTER):
                return "".join(buffer).strip()
            if key == "\x1b":
                return query
            if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if buffer:
                    buffer.pop()
            elif isinstance(key, str) and key.isprintable():
                buffer.append(key)
    finally:
        curses.curs_set(0)


def run_tui(args: Any) -> int:
    global curses
    try:
        import curses as curses_module

        curses = curses_module
        curses.wrapper(_run_tui, args)
    except KeyboardInterrupt:
        return 130
    except ImportError as error:
        print(
            f"The terminal UI requires Python curses on a Unix-like terminal: {error}",
            file=__import__("sys").stderr,
        )
        return 2
    return 0
