"""``python -m jev_router`` entry point."""

from __future__ import annotations

import sys

from jev_router.cli import main

if __name__ == "__main__":
    sys.exit(main())
