#!/usr/bin/env python3
"""Download public USCIS H-1B CSVs into data/h1b/. See jev_router.h1b_download."""

from __future__ import annotations

import sys

from jev_router.h1b_download import main

if __name__ == "__main__":
    sys.exit(main())
