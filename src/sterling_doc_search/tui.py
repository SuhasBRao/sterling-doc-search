from __future__ import annotations

import subprocess
import urllib.parse
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from .__main__ import (
    DEFAULT_KINDS,
    KINDS,
    SCOPES,
    ModelRanking,
    ProviderConfigurationError,
    SearchOutcome,
    SearchResult,
    _assert_index_outside_docs,
    _index_path,
    format_result_label,
    model_for_provider,
    resolve_provider_config,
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


@dataclass(frozen=True)
class SlashCommandSpec:
    name: str
    usage: str
    description: str
    takes_query: bool = False
    choices: tuple[str, ...] = ()


SLASH_COMMANDS: tuple[SlashCommandSpec, ...] = (
    SlashCommandSpec("/help", "/help", "List available slash commands"),
    SlashCommandSpec(
        "/api",
        "/api <q>",
        "Search out-of-box Java APIs only (scope oob)",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/ue",
        "/ue <q>",
        "Search user exits only (japi/ue)",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/schema",
        "/schema <q>",
        "Search XSD/XML/JSON schema documentation only",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/property",
        "/property <q>",
        "Search property reference documentation only",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/rest",
        "/rest <q>",
        "Search REST documentation only",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/all",
        "/all <q>",
        "Search all documentation kinds and API scopes",
        takes_query=True,
    ),
    SlashCommandSpec(
        "/scope",
        "/scope auto|oob|ue|schema|all",
        "Set the API scope used for searches",
        choices=SCOPES,
    ),
    SlashCommandSpec(
        "/ai",
        "/ai on|off",
        "Turn System One AI ranking on or off (omit argument to toggle)",
        choices=("on", "off"),
    ),
    SlashCommandSpec(
        "/provider",
        "/provider local|sarvam|remote",
        "Select the System One ranking provider",
        choices=("local", "sarvam", "remote"),
    ),
    SlashCommandSpec(
        "/limit",
        "/limit N",
        "Set the number of results to show",
    ),
    SlashCommandSpec("/clear", "/clear", "Clear the current query and results"),
    SlashCommandSpec("/quit", "/quit", "Quit the terminal UI"),
)
_SLASH_COMMAND_BY_NAME = {spec.name: spec for spec in SLASH_COMMANDS}
_SLASH_CHOICE_DESCRIPTIONS = {
    "/scope": {
        "auto": "Infer the scope from the query",
        "oob": "Out-of-box Java APIs only",
        "ue": "User exits only",
        "schema": "XSD/XML/JSON schemas only",
        "all": "Disable scope preference",
    },
    "/ai": {
        "on": "Enable System One reranking",
        "off": "Use lexical-only search",
    },
    "/provider": {
        "local": "Local Ollama System One",
        "sarvam": "Sarvam cloud System One",
        "remote": "Remote HTTPS System One",
    },
}


@dataclass(frozen=True)
class SlashSuggestion:
    command: str
    completion: str
    usage: str
    description: str


@dataclass(frozen=True)
class ParsedSlashCommand:
    raw: str
    name: str
    argument: str
    query: str
    valid: bool
    error: str = ""


@dataclass(frozen=True)
class SlashState:
    query: str = ""
    kinds: tuple[str, ...] = tuple(DEFAULT_KINDS)
    kind_explicit: bool = False
    scope: str = "auto"
    use_ai: bool = True
    provider: str = "local"
    limit: int = 8
    running: bool = True


@dataclass(frozen=True)
class SlashResult:
    state: SlashState
    rerun: bool = False
    message: str = ""
    help_text: str = ""
    clear_requested: bool = False


def format_slash_help() -> str:
    width = max(len(spec.usage) for spec in SLASH_COMMANDS) + 2
    lines = ["Slash commands (Tab completes, Enter runs, Esc cancels):"]
    for spec in SLASH_COMMANDS:
        lines.append(f"  {spec.usage:<{width}} {spec.description}")
    return "\n".join(lines)


def slash_suggestions(text: str) -> list[SlashSuggestion]:
    if not text.startswith("/"):
        return []
    body = text[1:]
    if " " in body or "\t" in body:
        parts = body.split(None, 1)
        if not parts:
            return []
        name = "/" + parts[0].lower()
        argument = parts[1].strip().lower() if len(parts) > 1 else ""
        spec = _SLASH_COMMAND_BY_NAME.get(name)
        if spec is None or not spec.choices:
            return []
        descriptions = _SLASH_CHOICE_DESCRIPTIONS.get(name, {})
        return [
            SlashSuggestion(
                command=spec.name,
                completion=f"{spec.name} {choice}",
                usage=f"{spec.name} {choice}",
                description=descriptions.get(choice, spec.description),
            )
            for choice in spec.choices
            if choice.startswith(argument)
        ]
    prefix = body.lower()
    return [
        SlashSuggestion(
            command=spec.name,
            completion=(
                f"{spec.name} " if (spec.takes_query or spec.choices) else spec.name
            ),
            usage=spec.usage,
            description=spec.description,
        )
        for spec in SLASH_COMMANDS
        if spec.name[1:].startswith(prefix)
    ]


def complete_slash_command(text: str, cycle: int = 0) -> str:
    suggestions = slash_suggestions(text)
    if not suggestions:
        return text
    return suggestions[cycle % len(suggestions)].completion


def parse_slash_command(text: str) -> ParsedSlashCommand:
    raw = text.strip()
    if not raw:
        return ParsedSlashCommand(
            raw=text,
            name="",
            argument="",
            query="",
            valid=False,
            error="Enter a slash command. Type /help for available commands.",
        )
    if not raw.startswith("/"):
        return ParsedSlashCommand(
            raw=text,
            name="",
            argument="",
            query="",
            valid=False,
            error="Slash commands start with /.",
        )
    parts = raw.split(maxsplit=1)
    name = parts[0].lower()
    argument = parts[1].strip() if len(parts) > 1 else ""
    spec = _SLASH_COMMAND_BY_NAME.get(name)
    if spec is None:
        return ParsedSlashCommand(
            raw=text,
            name=name,
            argument=argument,
            query="",
            valid=False,
            error=f"Unknown command: {parts[0]}. Type /help for available commands.",
        )
    if spec.takes_query:
        if not argument:
            return ParsedSlashCommand(
                raw=text,
                name=name,
                argument="",
                query="",
                valid=False,
                error=f"Usage: {spec.usage}",
            )
        return ParsedSlashCommand(
            raw=text,
            name=name,
            argument=argument,
            query=argument,
            valid=True,
        )
    if name == "/scope":
        value = argument.lower()
        if value not in SCOPES:
            return ParsedSlashCommand(
                raw=text,
                name=name,
                argument=value,
                query="",
                valid=False,
                error=f"Usage: {spec.usage}",
            )
        return ParsedSlashCommand(
            raw=text, name=name, argument=value, query="", valid=True
        )
    if name == "/ai":
        value = argument.lower() or "toggle"
        if value not in {"on", "off", "toggle"}:
            return ParsedSlashCommand(
                raw=text,
                name=name,
                argument=value,
                query="",
                valid=False,
                error="Usage: /ai on|off",
            )
        return ParsedSlashCommand(
            raw=text, name=name, argument=value, query="", valid=True
        )
    if name == "/provider":
        value = argument.lower()
        if value not in {"local", "sarvam", "remote"}:
            return ParsedSlashCommand(
                raw=text,
                name=name,
                argument=value,
                query="",
                valid=False,
                error=f"Usage: {spec.usage}",
            )
        return ParsedSlashCommand(
            raw=text, name=name, argument=value, query="", valid=True
        )
    if name == "/limit":
        if not argument or not argument.isdigit() or int(argument) < 1:
            return ParsedSlashCommand(
                raw=text,
                name=name,
                argument=argument,
                query="",
                valid=False,
                error="Usage: /limit N (positive integer)",
            )
        return ParsedSlashCommand(
            raw=text,
            name=name,
            argument=str(int(argument)),
            query="",
            valid=True,
        )
    if argument:
        return ParsedSlashCommand(
            raw=text,
            name=name,
            argument=argument,
            query="",
            valid=False,
            error=f"Usage: {spec.usage}",
        )
    return ParsedSlashCommand(
        raw=text, name=name, argument="", query="", valid=True
    )


def default_provider_check(provider: str) -> tuple[bool, str]:
    try:
        resolve_provider_config(provider, None, None, None)
    except (ProviderConfigurationError, ValueError, OSError) as error:
        return False, str(error)
    return True, ""


def apply_slash_command(
    state: SlashState,
    command: str,
    provider_check: Callable[[str], tuple[bool, str]] | None = None,
) -> SlashResult:
    parsed = parse_slash_command(command)
    if not parsed.valid:
        return SlashResult(state=state, message=parsed.error)
    name = parsed.name
    if name == "/help":
        return SlashResult(state=state, message="Slash command help", help_text=format_slash_help())
    if name == "/clear":
        return SlashResult(
            state=replace(state, query=""),
            message="Cleared query and results.",
            clear_requested=True,
        )
    if name == "/quit":
        return SlashResult(state=replace(state, running=False), message="Quitting.")
    if name in {"/api", "/ue", "/schema"}:
        scope = {"/api": "oob", "/ue": "ue", "/schema": "schema"}[name]
        new_state = replace(
            state,
            query=parsed.query,
            kinds=("api",),
            kind_explicit=True,
            scope=scope,
        )
        return SlashResult(
            state=new_state,
            rerun=True,
            message=f"Searching {scope.upper()} documentation: {parsed.query}",
        )
    if name == "/property":
        new_state = replace(
            state,
            query=parsed.query,
            kinds=("property",),
            kind_explicit=True,
            scope="auto",
        )
        return SlashResult(
            state=new_state,
            rerun=True,
            message=f"Searching property documentation: {parsed.query}",
        )
    if name == "/rest":
        new_state = replace(
            state,
            query=parsed.query,
            kinds=("rest",),
            kind_explicit=True,
            scope="auto",
        )
        return SlashResult(
            state=new_state,
            rerun=True,
            message=f"Searching REST documentation: {parsed.query}",
        )
    if name == "/all":
        new_state = replace(
            state,
            query=parsed.query,
            kinds=tuple(KINDS),
            kind_explicit=True,
            scope="all",
        )
        return SlashResult(
            state=new_state,
            rerun=True,
            message=f"Searching all documentation: {parsed.query}",
        )
    if name == "/scope":
        new_state = replace(state, scope=parsed.argument)
        return SlashResult(
            state=new_state,
            rerun=bool(state.query.strip()),
            message=f"Scope set to {parsed.argument}.",
        )
    if name == "/ai":
        use_ai = (not state.use_ai) if parsed.argument == "toggle" else parsed.argument == "on"
        new_state = replace(state, use_ai=use_ai)
        return SlashResult(
            state=new_state,
            rerun=bool(state.query.strip()),
            message="AI ranking enabled." if use_ai else "Lexical-only search enabled.",
        )
    if name == "/limit":
        new_state = replace(state, limit=int(parsed.argument))
        return SlashResult(
            state=new_state,
            rerun=bool(state.query.strip()),
            message=f"Result limit set to {new_state.limit}.",
        )
    if name == "/provider":
        new_state = replace(state, provider=parsed.argument)
        check = provider_check or default_provider_check
        ready, detail = check(parsed.argument)
        if not ready:
            reason = detail or "provider configuration is missing"
            return SlashResult(
                state=new_state,
                rerun=False,
                message=f"Provider set to {parsed.argument}, but not ready: {reason}",
            )
        message = f"Provider set to {parsed.argument}."
        if detail:
            message += f" {detail}"
        return SlashResult(
            state=new_state,
            rerun=bool(state.query.strip()),
            message=message,
        )
    return SlashResult(state=state, message=f"Unhandled command: {name}")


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
    scope: str = "auto",
    kinds: tuple[str, ...] | list[str] | None = None,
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
    kind_text = "+".join(kinds) if kinds else "default"
    ai_text = f"on ({model})" if use_ai else "off (lexical)"
    status_line = (
        f"{status}  |  kind: {kind_text} | scope: {scope} | "
        f"provider: {provider} | AI: {ai_text}"
    )
    _add(window, 2, 0, status_line, width)
    list_height = max(2, (height - 6) // 2)
    _add(
        window,
        3,
        0,
        "Results  (j/k or arrows; a: AI toggle; /: commands; e: edit query)",
        width,
        curses.A_BOLD,
    )
    first_visible = max(0, min(selected - list_height + 1, max(0, len(results) - list_height)))
    for row_index in range(list_height):
        result_index = first_visible + row_index
        if result_index >= len(results):
            break
        result = results[result_index]
        score = f" {result.relevance:.3f}" if result.relevance is not None else ""
        marker = ">" if result_index == selected else " "
        exact = "*" if result.exact else ("~" if result.identifier_match else "")
        line = f"{marker} {result_index + 1}. {format_result_label(result)}{exact}{score}"
        attr = curses.A_REVERSE if result_index == selected else 0
        _add(window, 4 + row_index, 0, line, width, attr)
    detail_start = 4 + list_height
    if detail_start < height - 2:
        _add(window, detail_start, 0, "Selected document", width, curses.A_BOLD)
        if results and 0 <= selected < len(results):
            result = results[selected]
            body_lines = [
                f"Kind: {result.kind} | Scope: {result.api_scope or '-'} | "
                f"Package: {result.package or '-'}",
                f"Identifier: {result.identifier}",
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
        "Enter: search  e: edit query  /: commands  r: rerun  a: AI  o: browser  q: quit",
        width,
        curses.A_REVERSE,
    )
    window.refresh()


def _show_help(stdscr: Any, help_text: str) -> None:
    stdscr.erase()
    height, width = stdscr.getmaxyx()
    _add(stdscr, 0, 0, "Slash command help", width, curses.A_BOLD)
    for index, line in enumerate(help_text.splitlines()[: max(0, height - 2)]):
        _add(stdscr, 1 + index, 0, line, width)
    if height > 1:
        _add(stdscr, height - 1, 0, "Press any key to return", width, curses.A_REVERSE)
    stdscr.refresh()
    stdscr.get_wch()


def _command_prompt(
    stdscr: Any,
    docs_root: Path,
    version: str | None,
    db_path: Path,
    state: SlashState,
    results: list[SearchResult],
    selected: int,
    detail_scroll: int,
    model: str,
) -> str | None:
    buffer = ["/"]
    cycle_source: str | None = None
    cycle_index = 0
    curses.curs_set(1)
    try:
        while True:
            text = "".join(buffer)
            suggestions = slash_suggestions(text)
            _draw(
                stdscr,
                docs_root,
                version,
                state.query,
                "Slash command: Tab completes, Enter runs, Esc cancels.",
                db_path,
                results,
                selected,
                detail_scroll,
                state.use_ai,
                model,
                state.provider,
                state.scope,
                state.kinds,
            )
            height, width = stdscr.getmaxyx()
            if height >= 4 and width >= 20:
                active_index = 0
                if cycle_source is not None and suggestions:
                    active_index = (cycle_index - 1) % len(suggestions)
                max_suggestions = max(1, height - 4)
                if len(suggestions) > max_suggestions:
                    start = max(
                        0,
                        min(
                            active_index - max_suggestions // 2,
                            len(suggestions) - max_suggestions,
                        ),
                    )
                    visible = list(range(start, start + max_suggestions))
                else:
                    visible = list(range(len(suggestions)))
                title_y = height - 2 - len(visible)
                if title_y < 3:
                    title_y = 3
                    visible = visible[: max(0, height - 5)]
                _add(
                    stdscr,
                    title_y,
                    0,
                    "Slash commands  (Tab: complete, Enter: run, Esc: cancel)",
                    width,
                    curses.A_BOLD,
                )
                for offset, index in enumerate(visible):
                    suggestion = suggestions[index]
                    line = f"{suggestion.usage} — {suggestion.description}"
                    attr = curses.A_REVERSE if index == active_index else 0
                    _add(stdscr, title_y + 1 + offset, 0, line, width, attr)
                _add(stdscr, height - 1, 0, f"> {text}", width, curses.A_REVERSE)
                try:
                    stdscr.move(height - 1, min(width - 1, 2 + len(text)))
                except curses.error:
                    pass
                stdscr.refresh()
            key = stdscr.get_wch()
            if key in ("\n", "\r", curses.KEY_ENTER):
                return text.strip()
            if key == "\x1b":
                return None
            if key == "\t":
                if suggestions:
                    if cycle_source is None:
                        cycle_source = text
                        cycle_index = 0
                    completed = complete_slash_command(cycle_source, cycle_index)
                    cycle_index += 1
                    buffer = list(completed)
                continue
            if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
                if buffer:
                    buffer.pop()
                cycle_source = None
                cycle_index = 0
            elif isinstance(key, str) and key.isprintable():
                buffer.append(key)
                cycle_source = None
                cycle_index = 0
    finally:
        curses.curs_set(0)


def _run_tui(stdscr: Any, args: Any) -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    try:
        curses.set_escdelay(25)
    except AttributeError:
        pass
    docs_root = args.docs_root
    db_path = _index_path(args)
    state = SlashState(
        query="",
        kinds=tuple(args.kind),
        kind_explicit=bool(getattr(args, "kind_explicit", False)),
        scope=getattr(args, "scope", "auto"),
        use_ai=not args.no_rerank,
        provider=args.provider,
        limit=args.limit,
    )
    status = "Ready; type a query then press Enter, or press / for commands."
    results: list[SearchResult] = []
    selected = 0
    detail_scroll = 0

    def current_model() -> str:
        return model_for_provider(state.provider, args.model) or "(model required)"

    def check_provider(provider_name: str) -> tuple[bool, str]:
        try:
            resolve_provider_config(
                provider_name,
                args.model_endpoint,
                args.model,
                args.api_key_env,
            )
        except (ProviderConfigurationError, ValueError, OSError) as error:
            return False, str(error)
        return True, ""

    def redraw() -> None:
        _draw(
            stdscr,
            docs_root,
            args.version,
            state.query,
            status,
            db_path,
            results,
            selected,
            detail_scroll,
            state.use_ai,
            current_model(),
            state.provider,
            state.scope,
            state.kinds,
        )

    def do_search() -> None:
        nonlocal results, selected, detail_scroll, status
        if not state.query.strip():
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
                state.query,
                list(state.kinds),
                state.limit,
                state.use_ai,
                args.model_endpoint,
                args.model,
                on_status,
                state.provider,
                args.api_key_env,
                scope=state.scope,
                explicit_kinds=state.kind_explicit,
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
    running = True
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
            result = apply_slash_command(state, "/ai toggle", provider_check=check_provider)
            state = result.state
            status = result.message
            if state.query.strip():
                do_search()
        elif key in ("r", "R"):
            do_search()
        elif key in ("/",):
            command = _command_prompt(
                stdscr,
                docs_root,
                args.version,
                db_path,
                state,
                results,
                selected,
                detail_scroll,
                current_model(),
            )
            if command:
                result = apply_slash_command(state, command, provider_check=check_provider)
                state = result.state
                if result.help_text:
                    _show_help(stdscr, result.help_text)
                    status = "Help closed."
                elif not state.running:
                    running = False
                elif result.clear_requested:
                    results = []
                    selected = 0
                    detail_scroll = 0
                    status = result.message
                else:
                    status = result.message
                    if result.rerun:
                        do_search()
        elif key in ("e", "E"):
            edited = _edit_query(
                stdscr,
                docs_root,
                args.version,
                db_path,
                state.query,
                results,
                selected,
                detail_scroll,
                state.use_ai,
                current_model(),
                state.provider,
                state.scope,
                state.kinds,
            )
            state = replace(state, query=edited)
            if edited:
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
    scope: str = "auto",
    kinds: tuple[str, ...] | list[str] | None = None,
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
                scope,
                kinds,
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
