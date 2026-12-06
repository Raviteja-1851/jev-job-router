"""Small text helpers shared by ingest, the gates, and the prompt builder."""

from __future__ import annotations

import re
from html import unescape

_HTML_BREAK = re.compile(r"<br\s*/?>", re.I)
_HTML_BLOCK_END = re.compile(r"</(p|div|li|h[1-6]|tr|ul|ol)>", re.I)
_HTML_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t]+")


def strip_html(text: str) -> str:
    text = _HTML_BREAK.sub("\n", text)
    text = _HTML_BLOCK_END.sub("\n", text)
    text = _HTML_TAG.sub(" ", text)
    text = unescape(text)
    text = _SPACE.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def trim_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip() + "…"


def trim_words(text: str, limit: int) -> str:
    words = text.split()
    if len(words) <= limit:
        return text
    return " ".join(words[:limit]) + "…"


def norm_name(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())
