"""Holds a stop that reaches a sign-in command while swe is still starting.

Both entry points (``swe`` and ``python -m swe.mcp``) call ``hold`` before
their heavier imports. The relay (``gateway_commands._run_gate_relayed``)
reads ``seen`` when it puts its own handlers in, and starts no warp-gate
after a stop: the run ends as stopped, exit 130, rather than with a
KeyboardInterrupt traceback or a death by SIGHUP. Only ``signal`` is
imported here, so holding costs nothing.
"""

import signal

# The commands a stop is held for, as each entry point sees its arguments:
# the sign-in commands, and `add --json`, which is relayed the same way.
_SIGN_IN = (["mcp", "gateway", "login"], ["mcp", "gateway", "logout"],
            ["gateway", "login"], ["gateway", "logout"])
_ADD = (["mcp", "gateway", "add"], ["gateway", "add"])


class EarlyStop:
    """A signal handler that only records the signals it got."""

    def __init__(self) -> None:
        self.seen: list[int] = []

    def __call__(self, signum, _frame) -> None:
        self.seen.append(signum)


def hold(argv: list[str]) -> None:
    """Hold SIGINT, SIGTERM and SIGHUP from here on when ``argv`` (the
    arguments after the program) is a sign-in command or ``add --json``
    (text ``add`` runs warp-gate in the terminal, which takes Ctrl-C
    itself)."""
    held = any(argv[:len(command)] == command for command in _SIGN_IN) or (
        any(argv[:len(command)] == command for command in _ADD) and "--json" in argv)
    if not held:
        return
    stop = EarlyStop()
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
