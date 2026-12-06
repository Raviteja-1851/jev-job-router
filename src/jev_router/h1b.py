"""Local lookup against USCIS H-1B Employer Data Hub CSVs.

No network calls. Download the CSVs with ``python -m jev_router.h1b_download``.
Employer names are normalized (lowercase, punctuation stripped, trailing legal
suffixes removed) and then matched exactly, by a token-prefix family
(``amazon`` matches ``amazon com services`` and does not match ``american``),
or fuzzily with rapidfuzz when no exact match exists. Fuzzy hits must still
share a token prefix so short or unrelated names do not false-match.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

DEFAULT_H1B_DIR = Path("data/h1b")
DEFAULT_YEARS = (2023, 2022, 2021)
FUZZY_CUTOFF = 95
# Very short normalized names are only allowed to match exactly.
MIN_FUZZY_CHARS = 4

# Dropped as whole tokens after lowercasing and punctuation stripping.
_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "group",
        "plc",
        "lp",
        "llp",
        "pllc",
        "pc",
        "na",
        "usa",
        "us",
        "the",
        "dba",
        "holdings",
        "holding",
    }
)

_PUNCT = re.compile(r"[^a-z0-9\s]+")
_SPACE = re.compile(r"\s+")


def normalize_employer(name: str | None) -> str:
    """Lowercase, strip punctuation and legal suffixes, collapse whitespace."""
    if not name:
        return ""
    text = name.lower().replace("&", " and ")
    text = _PUNCT.sub(" ", text)
    tokens = [tok for tok in text.split() if tok and tok not in _SUFFIXES]
    while tokens and tokens[-1] in {"and", "of"}:
        tokens.pop()
    return _SPACE.sub(" ", " ".join(tokens)).strip()


def _to_int(value: object) -> int:
    if value is None:
        return 0
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError:
        return 0


@dataclass
class EmployerRecord:
    display_name: str
    normalized: str
    approvals_recent: int = 0
    by_year: dict[int, int] = field(default_factory=dict)


class H1BIndex:
    """In-memory employer approval index for the most recent available FY files."""

    def __init__(
        self, data_dir: Path | str = DEFAULT_H1B_DIR, years: tuple[int, ...] = DEFAULT_YEARS
    ):
        self.data_dir = Path(data_dir)
        self.years = tuple(years)
        self.by_normalized: dict[str, EmployerRecord] = {}
        self._choices: list[str] = []
        self._load()

    def _load(self) -> None:
        for year in self.years:
            path = self.data_dir / f"h1b_datahubexport-{year}.csv"
            if not path.is_file():
                continue
            with path.open(newline="", encoding="utf-8", errors="replace") as handle:
                reader = csv.DictReader(handle)
                for row in reader:
                    name = (row.get("Employer") or "").strip()
                    if not name:
                        continue
                    key = normalize_employer(name)
                    if not key:
                        continue
                    approvals = _to_int(row.get("Initial Approval")) + _to_int(
                        row.get("Continuing Approval")
                    )
                    rec = self.by_normalized.get(key)
                    if rec is None:
                        rec = EmployerRecord(display_name=name, normalized=key)
                        self.by_normalized[key] = rec
                    rec.approvals_recent += approvals
                    rec.by_year[year] = rec.by_year.get(year, 0) + approvals
                    # Prefer a later-year display name when present.
                    if year == self.years[0]:
                        rec.display_name = name
        self._choices = [k for k in self.by_normalized if len(k) >= MIN_FUZZY_CHARS]

    def lookup(self, company: str) -> dict:
        """Return {matched_name, approvals_recent, match_score}.

        match_score is 100 for an exact normalized match, a 0-100 fuzz ratio
        for a fuzzy match, or None when nothing matched.
        """
        empty = {"matched_name": None, "approvals_recent": 0, "match_score": None}
        key = normalize_employer(company)
        if not key:
            return dict(empty)
        rec = self.by_normalized.get(key)
        score: float | int = 100
        # Token-prefix family: "amazon" matches "amazon com services", etc.
        # Approvals are summed across the family; the display name is the largest entity.
        if rec is None and (len(key) >= 6 or " " in key):
            prefix = key + " "
            family = [
                self.by_normalized[k] for k in self._choices if k == key or k.startswith(prefix)
            ]
            if family:
                best = max(family, key=lambda r: r.approvals_recent)
                rec = EmployerRecord(
                    display_name=best.display_name,
                    normalized=key,
                    approvals_recent=sum(r.approvals_recent for r in family),
                    by_year={},
                )
                score = 100
        if rec is None and self._choices and len(key) >= MIN_FUZZY_CHARS:
            hit = process.extractOne(
                key,
                self._choices,
                scorer=fuzz.token_sort_ratio,
                score_cutoff=FUZZY_CUTOFF,
            )
            if hit is not None:
                match_key, score, _ = hit
                if len(match_key) >= MIN_FUZZY_CHARS and (
                    match_key == key
                    or match_key.startswith(key + " ")
                    or key.startswith(match_key + " ")
                ):
                    rec = self.by_normalized[match_key]
                else:
                    rec = None
        if rec is None:
            return dict(empty)
        return {
            "matched_name": rec.display_name,
            "approvals_recent": int(rec.approvals_recent),
            "match_score": int(round(score)),
        }


@lru_cache(maxsize=4)
def load_index(data_dir: str, years: tuple[int, ...]) -> H1BIndex:
    return H1BIndex(data_dir, years)


def lookup_employer(
    company: str,
    data_dir: Path | str = DEFAULT_H1B_DIR,
    years: tuple[int, ...] = DEFAULT_YEARS,
) -> dict:
    return load_index(str(data_dir), tuple(years)).lookup(company)
