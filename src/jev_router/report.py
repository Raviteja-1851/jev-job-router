"""Rank scored postings and print the short review table."""

from __future__ import annotations

from typing import Any

from jev_router.scoring import cost_usd
from jev_router.textutil import trim_chars


def rank_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    order = {"APPLY": 0, "UNSURE": 1, "SKIP": 2, "ERROR": 3}

    def key(item: dict[str, Any]) -> tuple:
        verdict = item.get("verdict") or item.get("decision") or "SKIP"
        fit = float(item.get("fit") or 0)
        boost = float(item.get("rank_score") or fit)
        return (order.get(verdict, 9), -boost, -fit)

    ranked = sorted(records, key=key)
    for index, item in enumerate(ranked, start=1):
        item["rank"] = index
    return ranked


def summarize(
    records: list[dict[str, Any]],
    pre_skip: dict[str, int],
    input_usd_per_million: float = 0.042,
) -> dict[str, Any]:
    input_tokens = 0
    output_tokens = 0
    known = False
    skip_counts: dict[str, int] = dict(pre_skip)
    for item in records:
        usage = item.get("usage") or {}
        if usage.get("input_tokens") is not None:
            input_tokens += int(usage["input_tokens"])
            known = True
        if usage.get("output_tokens") is not None:
            output_tokens += int(usage["output_tokens"])
        verdict = item.get("verdict") or item.get("decision")
        if verdict == "SKIP" and item.get("skip_reason"):
            skip_counts[item["skip_reason"]] = skip_counts.get(item["skip_reason"], 0) + 1
    return {
        "apply": sum(1 for x in records if (x.get("verdict") or x.get("decision")) == "APPLY"),
        "unsure": sum(1 for x in records if (x.get("verdict") or x.get("decision")) == "UNSURE"),
        "skip": (
            sum(1 for x in records if (x.get("verdict") or x.get("decision")) == "SKIP")
            + pre_skip.get("already_applied", 0)
            + pre_skip.get("no_description", 0)
        ),
        "scored": sum(1 for x in records if (x.get("usage") or {}).get("input_tokens")),
        "error": sum(1 for x in records if x.get("error")),
        "skip_counts": skip_counts,
        "input_tokens": input_tokens if known else None,
        "output_tokens": output_tokens if known else None,
        "approx_cost_usd": cost_usd(input_tokens, input_usd_per_million) if known else None,
        "pricing": {
            "input_usd_per_million_tokens": input_usd_per_million,
            "output": "free",
        },
    }


def _cell(value: Any, width: int) -> str:
    text = "" if value is None else str(value).replace("\n", " ").strip()
    if len(text) <= width:
        return text.ljust(width)
    return text[: width - 1] + "…"


def one_line_reason(item: dict[str, Any]) -> str:
    return "; ".join(item.get("reasons") or [])


def print_table(
    ranked: list[dict[str, Any]], totals: dict[str, Any], top: int, considered: int
) -> None:
    applies = [r for r in ranked if r.get("verdict") == "APPLY"]
    unsures = [r for r in ranked if r.get("verdict") == "UNSURE"]
    shown = applies[:top]
    lines = [
        f"jev  APPLY {len(applies)} (showing top {len(shown)})  "
        f"UNSURE {len(unsures)}  SKIP {totals.get('skip', 0)}  "
        f"(considered {considered}; Jev scored {totals.get('scored', 0)})"
    ]
    lines.append(
        f"{'Vd':<7} {'Fit':<5} {'Yrs':<5} {'Location':<18} "
        f"{'Company':<20} {'Role':<28} {'Sponsor':<11} Reason"
    )
    if not shown and not unsures:
        lines.append("No APPLY or UNSURE rows.")
    for item in shown + unsures:
        fit = item.get("fit")
        fit_s = f"{fit:.2f}" if isinstance(fit, (int, float)) else "—"
        years_s = item.get("min_years") or ""
        if years_s == "not_stated":
            years_s = "n/s"
        row = (
            f"{_cell(item.get('verdict'), 7)} "
            f"{fit_s:<5} "
            f"{_cell(years_s, 5)} "
            f"{_cell(item.get('location'), 18)} "
            f"{_cell(item.get('company'), 20)} "
            f"{_cell(item.get('title'), 28)} "
            f"{_cell(item.get('sponsor'), 11)} "
        )
        reason = trim_chars(one_line_reason(item), 90)
        start = item.get("id") or ""
        if item.get("url"):
            start = f"{start}  {item['url']}" if start else item["url"]
        lines.append(row + reason)
        if start and item.get("verdict") in {"APPLY", "UNSURE"}:
            lines.append("        " + trim_chars(start, 110))
    skip_counts: dict[str, int] = totals.get("skip_counts") or {}
    parts = [f"{k}={v}" for k, v in sorted(skip_counts.items()) if v]
    lines.append("Skipped: " + ", ".join(parts) if parts else "Skipped: none")
    tokens = totals.get("input_tokens")
    cost = totals.get("approx_cost_usd")
    price = (totals.get("pricing") or {}).get("input_usd_per_million_tokens", 0.042)
    if tokens is not None:
        scored = totals.get("scored") or 0
        per = ""
        if scored:
            per = f"; ~{tokens // scored} tokens/call, ${((cost or 0) / scored):.6f}/call"
        lines.append(
            f"Jev: {scored} scored, {tokens} input tokens, ${cost:.6f} total "
            f"(${price}/M input, output free){per}"
        )
    text = "\n".join(lines)
    if text.count("\n") + 1 > 60:
        text = "\n".join(ln for ln in lines if not ln.startswith("        "))
    print(text)
