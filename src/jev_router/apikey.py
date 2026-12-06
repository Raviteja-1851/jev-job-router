"""API key access for the TypeSafe client.

The key is read only from the ``TYPESAFE_API_KEY`` environment variable.
This module does not open files, does not read other variables, and does not
log the value.
"""

from __future__ import annotations

import os

API_KEY_ENV = "TYPESAFE_API_KEY"


def read_api_key() -> str | None:
    """Return the stripped ``TYPESAFE_API_KEY`` value, or None when it is unset."""
    raw = os.environ.get(API_KEY_ENV)
    if raw is None:
        return None
    key = raw.strip()
    return key or None
