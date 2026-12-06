"""Shared fixtures for gate tests. All companies and descriptions are fictional."""

from __future__ import annotations

LONG = (
    "Northwind Labs is a fictional employer. This role builds LLM agents that draft "
    "internal reports and query a retrieval index. The work is Python automation "
    "around language models. It is not hardware, sales, or a contract placement. "
)

POSTING = {
    "id": "nw-100",
    "url": "https://jobs.example.com/northwind/ai-engineer",
    "title": "AI Engineer",
    "company": "Northwind Labs",
    "location": "Austin, TX",
    "locations": ["Austin, TX"],
    "description": LONG,
    "salaryMax": 140000,
    "salaryCurrency": "USD",
    "salaryPeriod": "yearly",
}


def posting(**overrides: object) -> dict:
    data = dict(POSTING)
    data.update(overrides)
    return data
