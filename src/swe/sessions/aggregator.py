"""Aggregate sessions from all tool parsers."""

import json
import os
import time

from swe.paths import SESSION_CACHE_FILE, atomic_write_text
from swe.sessions import failures, parse_cache
from swe.sessions.models import Session
from swe.sessions.parsers import (
    parse_claude,
    parse_cline,
    parse_codex,
    parse_continue,
    parse_copilot,
    parse_crush,
    parse_cursor,
    parse_devin,
    parse_droid,
    parse_forge,
    parse_freebuff,
    parse_gemini,
    parse_grok,
    parse_kilo,
    parse_opencode,
    parse_pi,
)

# (parser_fn, agent_filter_keys)
PARSER_REGISTRY: list[tuple[str, callable, tuple[str, ...]]] = [
    ("opencode", parse_opencode, ("opencode", "oc")),
    ("claude", parse_claude, ("claude", "cc")),
    ("gemini", parse_gemini, ("gemini", "gg")),
    ("codex", parse_codex, ("codex", "cx")),
    ("pi", parse_pi, ("pi",)),
    ("cursor", parse_cursor, ("cursor", "cs")),
    ("freebuff", parse_freebuff, ("freebuff", "fb")),
    ("droid", parse_droid, ("droid", "df", "factory")),
    ("copilot", parse_copilot, ("copilot", "cp")),
    ("devin", parse_devin, ("devin", "dv")),
    ("continue", parse_continue, ("continue", "cn", "ct")),
    ("crush", parse_crush, ("crush", "cr")),
    ("grok", parse_grok, ("grok", "gk")),
    ("cline", parse_cline, ("cline", "cl")),
    ("forge", parse_forge, ("forge", "fc")),
    ("kilo", parse_kilo, ("kilo", "ki")),
]

# Cache TTL in seconds (60s default)
_CACHE_TTL = 60.0


def _agent_matches(agent_filter: str | None, keys: tuple[str, ...]) -> bool:
    if not agent_filter:
        return True
    needle = agent_filter.lower()
    return needle in keys


def _load_cached_sessions(agent: str | None = None) -> list[Session] | None:
    """Load sessions from disk cache if fresh enough. Failures the scan
    cached are recorded again, those of ``agent``'s parsers only when
    given."""
    try:
        if not SESSION_CACHE_FILE.exists():
            return None
        with open(SESSION_CACHE_FILE) as f:
            data = json.load(f)
        cached_at = data.get("cached_at", 0)
        if time.time() - cached_at > _CACHE_TTL:
            return None
        raw = data.get("sessions", [])
        sessions = [
            Session(
                timestamp=s["timestamp"],
                agent=s["agent"],
                path=s["path"],
                title=s["title"],
                session_id=s["session_id"],
                tool_name=s["tool_name"],
                title_source=s.get("title_source", ""),
                account_home=s.get("account_home", ""),
                mirrored=bool(s.get("mirrored", False)),
            )
            for s in raw
        ]
        # A scan with a failing parser is cached with its failures, so a
        # read from the cache reports them as the scan did: the footer
        # names them, and the hub keeps that harness's last rows.
        failed = data.get("failed") or {}
        if isinstance(failed, dict):
            wanted = None if not agent else {
                name for name, _p, keys in PARSER_REGISTRY
                if _agent_matches(agent, keys)
            }
            for tool, message in failed.items():
                if wanted is None or tool in wanted:
                    failures.record_message(str(tool), str(message))
        return sessions
    except Exception:
        return None


def _save_cached_sessions(sessions: list[Session],
                          failed: dict[str, str] | None = None) -> None:
    """Persist sessions to disk cache, with the parsers that failed in
    the scan (tool -> message)."""
    try:
        SESSION_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cached_at": time.time(),
            "failed": dict(failed or {}),
            "sessions": [
                {
                    "timestamp": s.timestamp,
                    "agent": s.agent,
                    "path": s.path,
                    "title": s.title,
                    "session_id": s.session_id,
                    "tool_name": s.tool_name,
                    "title_source": s.title_source,
                    "account_home": s.account_home,
                    "mirrored": s.mirrored,
                }
                for s in sessions
            ],
        }
        # Titles are first prompts and paths are project dirs, the same
        # data parse_cache keeps private; atomic so a second swe reading
        # mid-write never sees half a file.
        atomic_write_text(SESSION_CACHE_FILE, json.dumps(payload), private=True)
        # private=True already takes group and other bits off; this also
        # sets the owner's back to read-write, as the cache always was.
        os.chmod(SESSION_CACHE_FILE, 0o600)
    except Exception:
        pass


def _run_parser(name: str, parser) -> list[Session]:
    """Run one parser, recording rather than propagating a failure."""
    try:
        sessions = parser()
    except Exception as exc:
        failures.record(name, exc)
        return []
    parse_cache.mark_ran(name)
    return sessions


def _run_all_parsers() -> list[Session]:
    """Execute all registered parsers and return raw session list."""
    sessions: list[Session] = []
    with parse_cache.activate():
        for name, parser, _keys in PARSER_REGISTRY:
            sessions.extend(_run_parser(name, parser))
    return sessions


def invalidate_cache() -> None:
    """Delete the session cache file (forces re-parse on next call)."""
    try:
        if SESSION_CACHE_FILE.exists():
            SESSION_CACHE_FILE.unlink()
    except Exception:
        pass


def get_all_sessions(limit=10, agent=None, cwd=None, use_cache=False) -> list[Session]:
    """Return sessions from all parsers, optionally filtered.

    When use_cache=True, reads from disk cache if fresh (within _CACHE_TTL).
    """
    if use_cache:
        cached = _load_cached_sessions(agent)
        if cached is not None:
            sessions = cached
        else:
            mark = failures.generation()
            sessions = _run_all_parsers()
            _save_cached_sessions(sessions, failures.failed_since(mark))
        # Apply agent filter post-hoc on cached sessions
        if agent:
            valid_names = {
                name for name, _p, keys in PARSER_REGISTRY
                if _agent_matches(agent, keys)
            }
            sessions = [s for s in sessions if s.tool_name in valid_names]
    else:
        # No cache: only run parsers matching the agent filter
        sessions: list[Session] = []
        with parse_cache.activate():
            for name, parser, keys in PARSER_REGISTRY:
                if _agent_matches(agent, keys):
                    sessions.extend(_run_parser(name, parser))

    if cwd:
        target_path = os.path.realpath(cwd)
        target_path_sep = target_path + os.sep
        filtered = []

        # ⚡ Bolt: Cache realpath results to avoid O(N) filesystem hits
        # since many sessions share the same base path
        realpath_cache: dict[str, str] = {}
        for session in sessions:
            # An empty path realpaths to the process cwd — matching every
            # --here — and a relative one resolves against wherever the
            # command ran. Neither is proof the session lived there.
            if not session.path or not os.path.isabs(session.path):
                continue
            if session.path not in realpath_cache:
                realpath_cache[session.path] = os.path.realpath(session.path)

            session_path = realpath_cache[session.path]
            if session_path == target_path or session_path.startswith(target_path_sep):
                filtered.append(session)
        sessions = filtered

    sessions.sort(key=lambda s: s.timestamp, reverse=True)

    if limit is not None:
        return sessions[:limit]
    return sessions
