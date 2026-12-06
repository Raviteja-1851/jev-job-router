"""Prompt and question schema for the cheap Jev model call.

Wording that depends on the seeker (years, degree, pay floor, excluded
employers, sponsorship) comes from config. The decision rules themselves are
the same ones the deterministic gates enforce.
"""

from __future__ import annotations

from typing import Any

from typesafe_sdk import Choice, Noul, Score

from jev_router.config import Config
from jev_router.textutil import strip_html, trim_chars


def _years_phrase(years: float) -> str:
    if float(years).is_integer():
        whole = int(years)
        return f"{whole} year" if whole == 1 else f"{whole} years"
    return f"{years:g} years"


def degree_rule(degree: str) -> str:
    if degree == "phd":
        return (
            "The candidate has a PhD, so a PhD, master's, or bachelor's alternative may be used. "
            "Use the lowest minimum among those paths."
        )
    if degree == "bachelors":
        return (
            "The candidate has a bachelor's degree and does not have a master's or a PhD. "
            "Do not use a master's-only or PhD-only alternative; use the non-graduate minimum."
        )
    return (
        "The candidate has a master's degree and does not have a PhD. "
        "Use a master's alternative if one is offered; never use a PhD-only path."
    )


def _sponsorship_rule(cfg: Config) -> str:
    if not cfg.needs_sponsorship:
        return (
            "Sponsorship is not a skip rule for this candidate. Do not SKIP only because a posting "
            "refuses visa sponsorship, is limited to US citizens or US persons, or requires a clearance."
        )
    return (
        "The candidate will need visa sponsorship. SKIP if the posting says no visa sponsorship, "
        "US citizens or US persons only, or requires a security clearance."
    )


def _excluded_rule(cfg: Config) -> str:
    if not cfg.excluded_companies:
        return "No employer is on the excluded-companies list."
    names = ", ".join(cfg.excluded_companies)
    return f"SKIP if the employer is one of these excluded companies: {names}."


def verdict_instructions(cfg: Config) -> str:
    skip_at = cfg.years_skip_at
    accept = cfg.max_acceptable_minimum
    skip_label = f"{int(skip_at)}+" if float(skip_at).is_integer() else f"{skip_at:g}+"
    accept_label = f"{int(accept)}+" if float(accept).is_integer() else f"{accept:g}+"
    grad = cfg.intern_grad_year
    return (
        "Give a decisive APPLY, SKIP, or UNSURE verdict for whether this candidate should apply. "
        f"The candidate has {_years_phrase(cfg.years_of_experience)} of experience. "
        f"{_sponsorship_rule(cfg)} "
        "Use UNSURE only when evidence is genuinely missing or conflicting. Otherwise decide. "
        "SKIP if any of these are true: (1) the job is not locatable in the USA "
        "(any US state or remote-US is OK; India, Germany, Canada, UK, EU, and similar are not — "
        "read location text and the description, not just a search filter); "
        f"(2) the minimum required experience is {skip_at:g} or more years "
        f"('{skip_label}' skips; '{accept_label}' is OK). Extract the strictest minimum that applies "
        "to this candidate from the posting text, not just any structured years field. If the text "
        f"states a higher minimum than the structured field, use the text. {degree_rule(cfg.degree)} "
        "If structured and text years conflict and the text is truncated or unclear, choose UNSURE "
        "rather than APPLY. (3) the level is Staff, Principal, Lead, Manager, Director, or Architect "
        f"(Senior is OK only if the minimum is {accept:g} years or less); (4) a PhD is required "
        "and the candidate does not have one; (5) a sponsorship, citizenship, or clearance blocker "
        "from the rule above; (6) staffing agency, C2C, contract-to-hire repost, or a staffing twin "
        "of a role already in the exclusion list; "
        f"(7) internship or new-grad class graduating {grad} or later; "
        "(8) the core work is hardware/CAD/GPU-infra, voice/telephony AI, data-science-only, "
        "bioinformatics, generic non-AI software/QA, Power Platform/low-code, or "
        "GTM/sales/customer-enablement; "
        f"(9) the listed pay maximum is under ${cfg.min_pay_usd:,.0f}/year; "
        f"(10) {_excluded_rule(cfg)} (11) the posting is closed or expired. "
        "Defense, utilities, and government / federal-contractor roles are allowed but should be "
        "scored a bit lower, not skipped for that reason alone."
    )


def build_questions(cfg: Config) -> dict[str, Any]:
    """Question schema for one ``system_one`` call. Keys are part of the contract."""
    skip_at = cfg.years_skip_at
    accept = cfg.max_acceptable_minimum
    over = f"{int(skip_at)}+" if float(skip_at).is_integer() else f"{skip_at:g}+"
    mid = (
        "3-4"
        if skip_at == 5
        else f"3-{int(skip_at) - 1 if float(skip_at).is_integer() else skip_at}"
    )
    band = f"{max(cfg.years_of_experience, 1):g} to {cfg.years_of_experience + 1:g}"
    return {
        "verdict": Choice(
            instructions=verdict_instructions(cfg),
            criteria={
                "APPLY": (
                    "The role is in the USA (or remote-US), the strictest applicable minimum years "
                    f"are {accept:g} or less (or a non-senior role with years not stated), the work "
                    "matches the résumé, and no skip rule applies."
                ),
                "SKIP": "At least one skip rule clearly applies.",
                "UNSURE": (
                    "Evidence is missing or conflicting (for example the location could be US or not, "
                    "a Senior role has no stated minimum years, or structured vs posting-text years "
                    "conflict and the text is truncated or unclear) and a skip rule cannot be confirmed."
                ),
            },
        ),
        "min_years": Choice(
            instructions=(
                "Extract the strictest minimum years of experience this job requires of this candidate. "
                "Read the posting text; if it states a higher minimum than any structured years field, "
                "use the text. Ignore preferred or nice-to-have figures and company-history dates. "
                f"{degree_rule(cfg.degree)} "
                f"'{accept:g}+' or 'at least {accept:g}' is {mid}. "
                f"'{over}', 'at least {skip_at:g}', or a range whose minimum is {skip_at:g} or higher "
                f"is {over}. If the years language is truncated or conflicts with the structured field "
                "and you cannot tell, choose not_stated (and verdict UNSURE), not a low guess."
            ),
            criteria={
                "0-2": "Minimum required is 0, 1, or 2 years, or entry/junior with no higher minimum.",
                mid: (
                    f"Minimum required is above 2 and at most {accept:g} years. "
                    f"'{accept:g}+' and 'at least {accept:g}' count here."
                ),
                over: (
                    f"Minimum required is {skip_at:g} or more years. "
                    f"'{over}' and ranges starting at {skip_at:g} or higher count here."
                ),
                "not_stated": "The posting does not state a minimum years of experience.",
            },
        ),
        "level": Choice(
            instructions="Seniority based on the title and posting.",
            criteria={
                "entry": (
                    f"Intern, junior, associate, engineer I, new-grad "
                    f"(not a {cfg.intern_grad_year}+ class, which is a separate skip)."
                ),
                "mid": "Mid-level, engineer II, or no senior/staff/lead title.",
                "senior": "Senior, Sr., or engineer III individual-contributor (not Staff/Lead/Principal).",
                "staff_plus": "Staff, principal, lead, manager, director, architect, head, or similar.",
            },
        ),
        "usa_location": Choice(
            instructions=(
                "Is this job locatable in the United States? Read the location field and the posting "
                "text. A US state, city, or remote-US is in the USA. A posting only in India, Germany, "
                "Canada, the UK, the EU, or another non-US country is outside. If both a US and a "
                "non-US site are listed and a US-based hire is clearly possible, choose usa. If you "
                "cannot tell, choose uncertain."
            ),
            criteria={
                "usa": "Onsite or hybrid in a US state, or clearly open to US-based hires.",
                "remote_us": "Remote, limited to the United States (or US time zones / US work authorization).",
                "outside_us": "Only outside the United States (India, Germany, Canada, UK, EU, etc.).",
                "uncertain": "Location is missing, global-remote with no country, or conflicting.",
            },
        ),
        "sponsorship_blocker": Noul(
            instructions=(
                "The posting says no visa sponsorship, US citizens or US persons only, "
                "or it requires a security clearance."
            ),
        ),
        "phd_required": Noul(instructions="A PhD is required (not merely preferred)."),
        "staffing_c2c": Noul(
            instructions=(
                "This is a staffing-agency, C2C, or contract-to-hire repost, or it is the same role "
                "already being hired through another firm in the exclusion list (a staffing twin)."
            ),
        ),
        "intern_or_grad_2027": Noul(
            instructions=(
                "This is an internship, apprenticeship, or a new-grad / university program for a class "
                f"graduating in {cfg.intern_grad_year} or later."
            ),
        ),
        "disallowed_domain": Noul(
            instructions=(
                "The core work is hardware/CAD/GPU-infra, voice or telephony AI, data-science-only or "
                "classic ML research, bioinformatics, generic non-AI software or QA, Power Platform / "
                "low-code, or GTM / sales / customer-enablement — not LLM apps, agentic workflows, "
                "RAG, or AI automation."
            ),
        ),
        "low_pay": Noul(
            instructions=(
                f"The listed maximum pay is under ${cfg.min_pay_usd:,.0f} per year "
                "(or the hourly/monthly equivalent)."
            ),
        ),
        "closed_expired": Noul(
            instructions="The posting is closed, expired, or no longer accepting applications.",
        ),
        "defense_utility_gov": Noul(
            instructions=(
                "The employer is primarily a defense contractor, a utility, or a government / federal "
                "agency or federal contractor. This is not a skip by itself; it only lowers ranking."
            ),
        ),
        "fit": Score(
            instructions=(
                "Judge the CANDIDATE RESUME against this JOB. Score how well the résumé's real work "
                f"(not keywords alone) fits the role. Candidate context: {cfg.summary}"
            ),
            criteria=[
                "0 Poor: disallowed or unrelated work (hardware/CAD/GPU-infra, voice, data-science-only, bioinformatics, generic SWE/QA, Power Platform, GTM) or no matching experience.",
                "1 Weak: only thin overlap; most requirements sit outside the demonstrated work.",
                "2 Mixed: some LLM, RAG, agent, or AI-automation work is in scope, but a large part leans on a weaker area or is a stretch.",
                "3 Good: core work is LLM applications, agentic workflows, RAG, or AI automation with a Python-like stack, and the résumé shows relevant production work.",
                f"4 Strong: closely matches the résumé — LLM agents, RAG, AI automation, Python and LLM APIs — at mid-level, around {band} years.",
            ],
        ),
    }


def format_signals(
    posting: dict[str, Any],
    tsenta: dict[str, Any],
    h1b: dict[str, Any],
    excl: dict[str, Any] | None,
    pre: dict[str, Any],
    cfg: Config,
) -> str:
    lines = ["COMPANY SIGNALS"]
    lines.append(
        "Posting sponsorship field: "
        + (str(tsenta.get("sponsorship")) if tsenta.get("sponsorship") is not None else "absent")
    )
    lines.append(f"citizenOnly: {tsenta.get('citizen_only')}")
    lines.append(f"clearanceRequired: {tsenta.get('clearance_required')}")
    lines.append(f"Candidate needs sponsorship: {cfg.needs_sponsorship}")
    if tsenta.get("h1b_sponsor") is not None or tsenta.get("h1b"):
        h1b_obj = tsenta.get("h1b") or {}
        extra = []
        if h1b_obj.get("lcaCount") is not None:
            extra.append(f"{h1b_obj['lcaCount']} LCAs")
        if h1b_obj.get("latestFy") is not None:
            extra.append(f"latest FY {h1b_obj['latestFy']}")
        lines.append(
            "Company H-1B history on the posting (not a promise this job sponsors): "
            f"{tsenta.get('h1b_sponsor')}" + ("; " + "; ".join(extra) if extra else "")
        )
    else:
        lines.append("Company H-1B history: not present on this posting")
    if h1b.get("matched_name"):
        lines.append(
            "USCIS H-1B Employer Data Hub (configured fiscal years, initial+continuing approvals): "
            f"matched {h1b['matched_name']!r}; {h1b['approvals_recent']} approvals "
            f"(match_score {h1b['match_score']})"
        )
    else:
        lines.append("USCIS H-1B Employer Data Hub: no employer match")
    lines.append(
        "Structured yearsOfExperienceMin/Max: "
        f"min={posting.get('yearsOfExperienceMin')}, max={posting.get('yearsOfExperienceMax')}"
    )
    text_y = pre.get("text_years") or {}
    if text_y.get("applicable") is not None:
        snippet = (text_y.get("snippets") or [""])[0][:180]
        lines.append(
            "Posting-text years (degree alternatives follow the candidate's degree): "
            f"{text_y['applicable']:g} years (bucket {text_y.get('bucket')})"
            + (f" — {snippet}" if snippet else "")
        )
        ymin = posting.get("yearsOfExperienceMin")
        try:
            ymin_n = int(ymin) if ymin is not None else None
        except (TypeError, ValueError):
            ymin_n = None
        if ymin_n is not None and text_y["applicable"] > ymin_n:
            lines.append(
                f"Use the posting-text minimum ({text_y['applicable']:g}) because it is higher "
                f"than the structured min={ymin_n}."
            )
    elif text_y.get("unclear"):
        lines.append(
            "Posting-text years are truncated or unclear. If they conflict with the structured "
            "years field, choose UNSURE rather than APPLY."
        )
    else:
        lines.append("Posting-text years: no required-years figure found in the description.")
    lines.append(
        f"jobType={posting.get('jobType')}, seniorityLevel={posting.get('seniorityLevel')}, "
        f"employmentType={posting.get('employmentType')}, workplaceType={posting.get('workplaceType')}"
    )
    lines.append(f"company_segment={posting.get('company_segment')}")
    lines.append("Target roles: " + ", ".join(cfg.target_roles))
    if cfg.excluded_companies:
        lines.append("Excluded companies: " + ", ".join(cfg.excluded_companies))
    pay = pre.get("pay")
    if pay is not None:
        lines.append(f"Listed pay maximum, annualized USD (approx): ${pay:,.0f}")
    else:
        lines.append(
            f"Listed pay: min={posting.get('salaryMin')} max={posting.get('salaryMax')} "
            f"{posting.get('salaryCurrency')} {posting.get('salaryPeriod')} (could not annualize)"
        )
    lines.append(f"Pay floor: ${cfg.min_pay_usd:,.0f}")
    lines.append(f"Structured location classification: {pre.get('loc_class')}")
    if excl and excl.get("summaries"):
        lines.append("Roles already excluded (for staffing-twin checks), up to 80:")
        for row in excl["summaries"][:40]:
            lines.append(f"- {row}")
    return "\n".join(lines)


def build_state(
    resume: str,
    posting: dict[str, Any],
    tsenta: dict[str, Any],
    h1b: dict[str, Any],
    excl: dict[str, Any] | None,
    pre: dict[str, Any],
    cfg: Config,
) -> str:
    description = trim_chars(
        strip_html(str(posting.get("description") or "")), cfg.description_limit
    )
    location = str(posting.get("location") or "").strip()
    job = "\n".join(
        [
            "JOB",
            f"Title: {str(posting.get('title') or '').strip()}",
            f"Company: {str(posting.get('company') or '').strip()}",
            f"Location: {location}",
            "Structured yearsOfExperienceMin/Max: "
            f"min={posting.get('yearsOfExperienceMin')}, max={posting.get('yearsOfExperienceMax')} "
            "(confirm against the posting text; if the text states a higher minimum, use the text. "
            f"{degree_rule(cfg.degree)})",
            "",
            description,
        ]
    )
    candidate = "\n".join(
        [
            "CANDIDATE",
            cfg.summary,
            f"Experience: {_years_phrase(cfg.years_of_experience)}.",
            f"Degree path for alternatives: {cfg.degree}.",
            f"Needs sponsorship: {cfg.needs_sponsorship}.",
            "Target roles: " + ", ".join(cfg.target_roles),
        ]
    )
    return "\n\n".join(
        [
            candidate,
            "CANDIDATE RESUME",
            resume,
            job,
            format_signals(posting, tsenta, h1b, excl, pre, cfg),
        ]
    )
