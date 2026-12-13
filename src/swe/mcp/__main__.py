"""Allow ``python -m swe.mcp``."""

import sys

# Before anything heavy, as `swe` does: a stop that reaches `gateway
# login` or `logout` while it is still starting is held for the relay.
from swe.early_stop import hold

hold(sys.argv[1:])

from swe.mcp.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
