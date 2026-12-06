"""Call Jev and merge its answers with the deterministic pre-gates.

APPLY and SKIP are decisive. UNSURE is the only verdict that can be asked
again, and only when ``model.unsure_escalation`` names a stronger model.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from typesafe_sdk import (
    TypeSafeAPIConnectionError,
    TypeSafeAPIError,
    TypeSafeAPITimeoutError,
)

from jev_router.apikey import read_api_key
from jev_router.config import DEFAULT_CONFIG, Config
from jev_router.gate import precheck, tsenta_signals, years_bucket, years_skip_labels
from jev_router.h1b import lookup_employer
from jev_router.prompts import build_questions, build_state

_NOUL_KEYS = (
    "sponsorship_blocker",
    "phd_required",
    "staffing_c2c",
    "intern_or_grad_2027",
    "disallowed_domain",
    "low_pay",
    "closed_expired",
    "defense_utility_gov",
)


def cost_usd(input_tokens: int | None, usd_per_million: float) -> float | None:
    if input_tokens is None:
        return None
    return round(input_tokens * usd_per_million / 1_000_000, 8)


def _to_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _noul(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _money_short(amount: float) -> str:
    if amount >= 1000 and amount % 1000 == 0:
        return f"${amount / 1000:.0f}k"
    return f"${amount:,.0f}"


def _public_error(exc: BaseException) -> str:
    text = str(exc)
    key = read_api_key()
    if key:
        text = text.replace(key, "[redacted]")
    return text


def merge_verdict(
    answers: dict[str, Any] | None,
    pre: dict[str, Any],
    tsenta: dict[str, Any],
    posting: dict[str, Any],
    config: Config | None = None,
) -> tuple[str, list[str], str, str]:
    """Return verdict, reasons, skip/unsure code, and the required-years label."""
    cfg = config or DEFAULT_CONFIG
    reasons: list[str] = []
    code = ""
    years = pre.get("years_label") or "not_stated"
    over = years_bucket(cfg.years_skip_at, cfg.years_skip_at)
    skip_labels = years_skip_labels(cfg.years_skip_at)
    if years == "not_stated" and answers:
        years = str(answers.get("min_years") or "not_stated")
    elif answers and str(answers.get("min_years") or "") == over:
        # The model may catch a text minimum the parser missed.
        years = over
    if years == "not_stated" and posting.get("yearsOfExperienceMin") is not None:
        years = years_bucket(_to_int(posting.get("yearsOfExperienceMin")), cfg.years_skip_at)

    if pre.get("verdict") == "SKIP":
        return (
            "SKIP",
            list(pre.get("reasons") or ["deterministic skip"]),
            pre.get("code") or "precheck",
            years,
        )
    if pre.get("verdict") == "UNSURE":
        return (
            "UNSURE",
            list(pre.get("reasons") or ["insufficient evidence"]),
            pre.get("code") or "unsure",
            years,
        )

    if not answers:
        return "UNSURE", ["no Jev answers and no decisive structured skip"], "unsure", years

    jev_verdict = str(answers.get("verdict") or "UNSURE")
    level = answers.get("level")
    loc = answers.get("usa_location")
    fit = float(answers.get("fit") or 0)

    def skip(reason: str, skip_code: str) -> tuple[str, list[str], str, str]:
        return "SKIP", reasons + [reason], skip_code, years

    if loc == "outside_us":
        return skip("Jev: job is not locatable in the USA", "location")
    if years in skip_labels:
        return skip(f"minimum required experience is {over} years", "years_5+")
    if level == "staff_plus":
        return skip("level is Staff/Principal/Lead/Manager/Director/Architect", "staff_lead")
    if level == "senior" and years in skip_labels:
        return skip(f"Senior role with a {over} year minimum", "years_5+")
    if cfg.degree != "phd" and _noul(answers.get("phd_required")) > 0.5:
        return skip(f"PhD is required (noul={_noul(answers.get('phd_required')):.2f})", "phd")
    if cfg.needs_sponsorship and (
        tsenta.get("sponsorship_label") == "no"
        or tsenta.get("citizen_only") is True
        or tsenta.get("clearance_required") is True
    ):
        return skip("structured no-sponsorship / citizen / clearance", "no_sponsor")
    if cfg.needs_sponsorship and _noul(answers.get("sponsorship_blocker")) > 0.5:
        return skip(
            "posting blocks sponsorship or requires clearance "
            f"(noul={_noul(answers.get('sponsorship_blocker')):.2f})",
            "no_sponsor",
        )
    if _noul(answers.get("staffing_c2c")) > 0.5:
        return skip("staffing agency, C2C, or staffing twin", "staffing")
    if _noul(answers.get("intern_or_grad_2027")) > 0.5:
        return skip(f"internship or new-grad class of {cfg.intern_grad_year}+", "intern_grad")
    if _noul(answers.get("disallowed_domain")) > 0.5:
        return skip(
            "disallowed domain (hardware/CAD/GPU-infra, voice, DS-only, bioinformatics, "
            "generic SWE/QA, Power Platform, or GTM)",
            "domain",
        )
    if _noul(answers.get("low_pay")) > 0.5 or (
        pre.get("pay") is not None and pre["pay"] < cfg.min_pay_usd
    ):
        return skip(f"pay maximum is under {_money_short(cfg.min_pay_usd)}/year", "low_pay")
    if _noul(answers.get("closed_expired")) > 0.5:
        return skip("posting is closed or expired", "closed")
    if fit < cfg.fit_apply_min and jev_verdict != "UNSURE":
        return skip(f"role fit is below mixed ({fit:.2f} < {cfg.fit_apply_min})", "poor_fit")

    if level == "senior" and years == "not_stated" and posting.get("yearsOfExperienceMin") is None:
        return (
            "UNSURE",
            reasons + ["Senior title but minimum years are not stated"],
            "unsure_years",
            years,
        )
    if loc == "uncertain" and pre.get("loc_class") in {None, "uncertain"}:
        return (
            "UNSURE",
            reasons + ["location is ambiguous (not clearly US or clearly abroad)"],
            "unsure_location",
            years,
        )
    if jev_verdict == "UNSURE":
        return (
            "UNSURE",
            reasons + ["Jev marked UNSURE (missing or conflicting evidence)"],
            "unsure",
            years,
        )
    if jev_verdict == "SKIP":
        return skip(f"Jev overall SKIP (fit {fit:.2f}; no single flag above threshold)", "jev_skip")

    reasons.append(f"fit {fit:.2f}; no hard blockers")
    if years == "not_stated":
        reasons.append(f"years not stated; judged by level={level}")
    return "APPLY", reasons, code, years


def sponsor_label(tsenta: dict[str, Any], h1b: dict[str, Any], reasons: list[str]) -> str:
    if any("no-sponsorship" in r or "blocks sponsorship" in r or "citizen" in r for r in reasons):
        return "blocks"
    lca = None
    if isinstance(tsenta.get("h1b"), dict):
        lca = tsenta["h1b"].get("lcaCount")
    if tsenta.get("h1b_sponsor") is True or _to_int(lca) > 0:
        return f"tsenta:{_to_int(lca) or 'yes'}"
    if _to_int(h1b.get("approvals_recent")) > 0:
        return f"uscis:{h1b['approvals_recent']}"
    if tsenta.get("sponsorship_label") == "yes":
        return "tsenta:yes"
    return "unknown"


def call_jev(client: Any, state: str, questions: dict[str, Any], model: str | None = None) -> Any:
    kwargs: dict[str, Any] = {}
    if model:
        kwargs["model"] = model
    try:
        return client.system_one(state, questions, **kwargs)
    except (TypeSafeAPIConnectionError, TypeSafeAPITimeoutError):
        time.sleep(1)
        return client.system_one(state, questions, **kwargs)


def parse_response(
    response: Any, usd_per_million: float
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    answers = {
        "verdict": response.choices["verdict"].choice,
        "min_years": response.choices["min_years"].choice,
        "level": response.choices["level"].choice,
        "usa_location": response.choices["usa_location"].choice,
        "fit": response.scores["fit"].score,
    }
    for key in _NOUL_KEYS:
        answers[key] = response.nouls[key].noul
    confidences = {
        "verdict": response.choices["verdict"].confidence,
        "min_years": response.choices["min_years"].confidence,
        "level": response.choices["level"].confidence,
        "usa_location": response.choices["usa_location"].confidence,
        "fit": response.scores["fit"].confidence,
    }
    usage = {
        "input_tokens": getattr(response.usage, "input_tokens", None),
        "output_tokens": getattr(response.usage, "output_tokens", None),
    }
    usage["approx_cost_usd"] = cost_usd(usage["input_tokens"], usd_per_million)
    return answers, confidences, usage


def _add_usage(
    left: dict[str, Any], right: dict[str, Any], usd_per_million: float
) -> dict[str, Any]:
    def add(key: str) -> int | None:
        a, b = left.get(key), right.get(key)
        if a is None and b is None:
            return None
        return int(a or 0) + int(b or 0)

    tokens = add("input_tokens")
    return {
        "input_tokens": tokens,
        "output_tokens": add("output_tokens"),
        "approx_cost_usd": cost_usd(tokens, usd_per_million),
    }


def append_log(path: Any, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _location_of(posting: dict[str, Any]) -> str:
    return str(posting.get("location") or "").strip()


def evaluate_posting(
    client: Any | None,
    posting: dict[str, Any],
    resume: str,
    h1b_dir: Any,
    log_path: Any,
    excl: dict[str, Any] | None,
    call_model: bool,
    config: Config | None = None,
) -> dict[str, Any]:
    cfg = config or DEFAULT_CONFIG
    company = str(posting.get("company") or "").strip()
    title = str(posting.get("title") or "").strip()
    tsenta = tsenta_signals(posting)
    h1b = lookup_employer(company, data_dir=h1b_dir, years=cfg.h1b_years)
    pre = precheck(posting, tsenta, excl, cfg)
    now = datetime.now(UTC).astimezone().isoformat(timespec="seconds")
    answers = None
    confidences: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    model = None
    escalated = False

    if pre.get("verdict") in {"SKIP", "UNSURE"}:
        call_model = False
    if call_model and client is not None:
        state = build_state(resume, posting, tsenta, h1b, excl, pre, cfg)
        questions = build_questions(cfg)
        try:
            response = call_jev(client, state, questions)
            answers, confidences, usage = parse_response(response, cfg.input_usd_per_million)
            model = getattr(response, "model", None)
            if cfg.unsure_escalation_model:
                tentative, _, _, _ = merge_verdict(answers, pre, tsenta, posting, cfg)
                if tentative == "UNSURE":
                    response2 = call_jev(
                        client, state, questions, model=cfg.unsure_escalation_model
                    )
                    answers2, conf2, usage2 = parse_response(response2, cfg.input_usd_per_million)
                    usage = _add_usage(usage, usage2, cfg.input_usd_per_million)
                    escalated = True
                    tentative2, _, _, _ = merge_verdict(answers2, pre, tsenta, posting, cfg)
                    if tentative2 != "UNSURE":
                        answers, confidences = answers2, conf2
                        model = getattr(response2, "model", None) or cfg.unsure_escalation_model
        except TypeSafeAPIError as exc:
            kind = "out_of_credits" if exc.status == 402 else "api_error"
            reasons = (
                ["TypeSafe API returned 402: out of credits. Add credits and retry."]
                if kind == "out_of_credits"
                else [f"TypeSafe API error {exc.status}: {_public_error(exc)}"]
            )
            if pre.get("verdict") != "SKIP":
                err = {
                    "id": posting.get("id"),
                    "url": posting.get("url"),
                    "company": company,
                    "title": title,
                    "location": _location_of(posting),
                    "verdict": "UNSURE",
                    "decision": "UNSURE",
                    "reasons": reasons,
                    "skip_reason": "error",
                    "error": kind,
                    "status": exc.status,
                    "timestamp": now,
                }
                append_log(log_path, err)
                return err
        except (TypeSafeAPIConnectionError, TypeSafeAPITimeoutError) as exc:
            if pre.get("verdict") != "SKIP":
                err = {
                    "id": posting.get("id"),
                    "url": posting.get("url"),
                    "company": company,
                    "title": title,
                    "location": _location_of(posting),
                    "verdict": "UNSURE",
                    "decision": "UNSURE",
                    "reasons": [f"network error after one retry: {_public_error(exc)}"],
                    "skip_reason": "error",
                    "error": "network_error",
                    "timestamp": now,
                }
                append_log(log_path, err)
                return err

    verdict, reasons, skip_reason, years = merge_verdict(answers, pre, tsenta, posting, cfg)
    fit = round(float(answers["fit"]), 4) if answers and answers.get("fit") is not None else None
    defense = _noul(answers.get("defense_utility_gov")) if answers else 0.0
    rank_score = 0.0
    if verdict == "APPLY" and fit is not None:
        rank_score = fit
        sponsored = (
            tsenta.get("sponsorship_label") == "yes"
            or bool(tsenta.get("h1b_sponsor"))
            or _to_int((h1b or {}).get("approvals_recent")) > 0
        )
        if sponsored:
            rank_score += cfg.sponsorship_fit_boost
        if defense > 0.5:
            rank_score -= cfg.defense_penalty
    record: dict[str, Any] = {
        "id": posting.get("id"),
        "url": posting.get("url"),
        "company": company,
        "title": title,
        "location": _location_of(posting),
        "verdict": verdict,
        "decision": verdict,
        "reasons": reasons,
        "skip_reason": skip_reason,
        "min_years": years,
        "level": answers.get("level") if answers else None,
        "usa_location": answers.get("usa_location") if answers else pre.get("loc_class"),
        "fit": fit,
        "rank_score": round(rank_score, 4),
        "sponsor": sponsor_label(tsenta, h1b, reasons),
        "defense_utility_gov": round(defense, 4) if answers else None,
        "confidences": {k: round(float(v), 4) for k, v in confidences.items()}
        if confidences
        else {},
        "h1b": h1b,
        "tsenta_sponsorship": {
            "sponsorship": tsenta.get("sponsorship"),
            "citizen_only": tsenta.get("citizen_only"),
            "clearance_required": tsenta.get("clearance_required"),
            "h1b_sponsor": tsenta.get("h1b_sponsor"),
            "h1b": tsenta.get("h1b"),
        },
        "usage": usage,
        "model": model,
        "precheck": pre.get("code") or None,
        "timestamp": now,
    }
    if escalated:
        record["escalated"] = True
    append_log(log_path, record)
    return record
