"""Candidate settings loaded from YAML.

Hard-coded seeker details do not live in the gate. Copy
``config.example.yaml`` to ``config.yaml`` (gitignored) and edit it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_SUMMARY = (
    "AI engineer with about 4 years of experience. Strongest work is LLM agents, "
    "agentic workflows, retrieval-augmented generation, and automation in Python. "
    "Weaker fits: classic ML research, hardware, voice or telephony, data-science-only "
    "roles, bioinformatics, generic non-AI software or QA, low-code platforms, and "
    "sales or customer-enablement."
)

DEFAULT_ROLES = (
    "AI Engineer",
    "Applied AI Engineer",
    "LLM Engineer",
    "Agentic AI Engineer",
    "AI Automation Engineer",
    "Machine Learning Engineer",
    "GenAI Engineer",
    "Generative AI Engineer",
    "AI Solutions Engineer",
)

_DEGREES = frozenset({"bachelors", "masters", "phd"})


@dataclass(frozen=True)
class Config:
    """Tunables for one job search. Defaults match ``config.example.yaml``."""

    years_of_experience: float = 4.0
    max_acceptable_minimum: float = 4.0
    degree: str = "masters"
    summary: str = DEFAULT_SUMMARY
    needs_sponsorship: bool = True
    min_pay_usd: float = 70_000.0
    excluded_companies: tuple[str, ...] = ()
    target_roles: tuple[str, ...] = DEFAULT_ROLES
    intern_grad_year: int = 2027
    min_description_chars: int = 200
    description_limit: int = 6000
    resume_word_limit: int = 2500
    top_n: int = 10
    fit_apply_min: float = 2.0
    sponsorship_fit_boost: float = 0.35
    defense_penalty: float = 0.8
    model: str = "jev-latest"
    unsure_escalation_model: str | None = None
    input_usd_per_million: float = 0.042
    h1b_dir: str = "data/h1b"
    h1b_years: tuple[int, ...] = (2023, 2022, 2021)
    resume_path: str = "resume.txt"
    log_path: str = "decisions.jsonl"

    @property
    def years_skip_at(self) -> float:
        """Required-years floor that is too high. 4 accepted means 5+ skips."""
        return float(self.max_acceptable_minimum) + 1.0


DEFAULT_CONFIG = Config()


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise SystemExit(f"Config section {key!r} must be a mapping.")
    return value


def _as_tuple(value: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if value is None:
        return fallback
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise SystemExit("Expected a list of strings in config.")
    return tuple(str(item).strip() for item in value if str(item).strip())


def _as_int_tuple(value: Any, fallback: tuple[int, ...]) -> tuple[int, ...]:
    if value is None:
        return fallback
    if not isinstance(value, list) or not value:
        raise SystemExit("h1b.years must be a non-empty list of fiscal years.")
    return tuple(int(item) for item in value)


def config_from_mapping(data: dict[str, Any]) -> Config:
    """Overlay a parsed YAML mapping on the built-in defaults."""
    base = DEFAULT_CONFIG
    candidate = _section(data, "candidate")
    pay = _section(data, "pay")
    companies = _section(data, "companies")
    roles = _section(data, "roles")
    gates = _section(data, "gates")
    ranking = _section(data, "ranking")
    model = _section(data, "model")
    h1b = _section(data, "h1b")
    paths = _section(data, "paths")

    degree = str(candidate.get("degree", base.degree)).strip().lower()
    if degree not in _DEGREES:
        raise SystemExit(f"candidate.degree must be one of {sorted(_DEGREES)}, not {degree!r}.")

    escalation = model.get("unsure_escalation", base.unsure_escalation_model)
    if isinstance(escalation, str):
        escalation = escalation.strip() or None

    summary = candidate.get("summary", base.summary)
    if isinstance(summary, str):
        summary = " ".join(summary.split())
    else:
        raise SystemExit("candidate.summary must be a string.")

    return Config(
        years_of_experience=float(candidate.get("years_of_experience", base.years_of_experience)),
        max_acceptable_minimum=float(
            candidate.get("max_acceptable_minimum", base.max_acceptable_minimum)
        ),
        degree=degree,
        summary=summary or base.summary,
        needs_sponsorship=bool(candidate.get("needs_sponsorship", base.needs_sponsorship)),
        min_pay_usd=float(pay.get("minimum_usd", base.min_pay_usd)),
        excluded_companies=_as_tuple(companies.get("exclude"), base.excluded_companies),
        target_roles=_as_tuple(roles.get("targets"), base.target_roles),
        intern_grad_year=int(gates.get("intern_grad_year", base.intern_grad_year)),
        min_description_chars=int(gates.get("min_description_chars", base.min_description_chars)),
        description_limit=int(gates.get("description_char_limit", base.description_limit)),
        resume_word_limit=int(gates.get("resume_word_limit", base.resume_word_limit)),
        top_n=int(ranking.get("top", base.top_n)),
        fit_apply_min=float(ranking.get("fit_apply_min", base.fit_apply_min)),
        sponsorship_fit_boost=float(
            ranking.get("sponsorship_fit_boost", base.sponsorship_fit_boost)
        ),
        defense_penalty=float(ranking.get("defense_penalty", base.defense_penalty)),
        model=str(model.get("name", base.model)).strip() or base.model,
        unsure_escalation_model=escalation,
        input_usd_per_million=float(
            model.get("input_usd_per_million_tokens", base.input_usd_per_million)
        ),
        h1b_dir=str(h1b.get("data_dir", base.h1b_dir)).strip() or base.h1b_dir,
        h1b_years=_as_int_tuple(h1b.get("years"), base.h1b_years),
        resume_path=str(paths.get("resume", base.resume_path)).strip() or base.resume_path,
        log_path=str(paths.get("log", base.log_path)).strip() or base.log_path,
    )


def load_config(path: Path | str | None) -> Config:
    """Load YAML config. ``None`` returns the built-in defaults."""
    if path is None:
        return DEFAULT_CONFIG
    file = Path(path)
    if not file.is_file():
        raise SystemExit(f"Config file not found: {file}")
    loaded = yaml.safe_load(file.read_text(encoding="utf-8")) or {}
    if not isinstance(loaded, dict):
        raise SystemExit(f"Config must be a mapping: {file}")
    return config_from_mapping(loaded)


def discover_config(explicit: str | None, cwd: Path | None = None) -> Config:
    """Resolve ``--config``, then ``./config.yaml``, then ``./config.example.yaml``."""
    if explicit:
        return load_config(explicit)
    root = cwd or Path.cwd()
    local = root / "config.yaml"
    if local.is_file():
        return load_config(local)
    example = root / "config.example.yaml"
    if example.is_file():
        return load_config(example)
    return DEFAULT_CONFIG
