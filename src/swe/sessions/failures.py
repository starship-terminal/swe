"""Record parser failures instead of swallowing them.

Session parsers catch broadly on purpose: one harness with a corrupt file
should not take down `swe session` for the other nineteen. The cost is that a
crashing parser looks exactly like a harness you have never used, which is how
a NameError in the cursor parser hid 84 sessions for as long as it did.

So failures are still caught, but recorded here and surfaced in the footer.
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_failures: dict[str, str] = {}
# Every record() bumps the generation; ``_at`` is each tool's newest. A
# caller that read the generation before a scan asks ``failed_since``
# which tools failed during it (the hub's catalog keeps their last rows).
_generation = 0
_at: dict[str, int] = {}


def record(tool: str, exc: BaseException) -> None:
    """Note that ``tool``'s parser raised. Last error per tool wins."""
    record_message(tool, f"{type(exc).__name__}: {exc}")


def record_message(tool: str, message: str) -> None:
    """``record`` with the message already written (a cached scan's)."""
    global _generation
    with _lock:
        _generation += 1
        _failures[tool] = message
        _at[tool] = _generation


def generation() -> int:
    """A mark to pass to ``failed_since`` after a scan."""
    with _lock:
        return _generation


def failed_since(mark: int) -> dict[str, str]:
    """Tools whose parser failed after ``mark``, tool -> message. Process
    wide: a failure on another thread meanwhile is in it too."""
    with _lock:
        return {t: _failures[t] for t, at in _at.items() if at > mark}


def snapshot() -> dict[str, str]:
    """Failures recorded so far, tool -> message."""
    with _lock:
        return dict(_failures)


def clear() -> None:
    with _lock:
        _failures.clear()
        _at.clear()
