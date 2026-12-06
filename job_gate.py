#!/usr/bin/env python3
"""Score and rank job postings for a job seeker using TypeSafe Jev.

The calling agent should only manually review UNSURE rows. Decisive APPLY /
SKIP verdicts are produced here: cheap deterministic checks on Tsenta
structured fields, plus one Jev system_one call per remaining posting.

Accepts a simple JSON list or raw Tsenta MCP write_to_file dumps.
The TypeSafe API key is read from TYPESAFE_API_KEY by the SDK. This program
never prints, logs, or writes that value.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from typesafe_sdk import (
    Choice,
    Noul,
    RetryPolicy,
    Score,
    TypeSafeAPIConnectionError,
    TypeSafeAPIError,
    TypeSafeAPITimeoutError,
    TypeSafeClient,
)

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from h1b_lookup import lookup_employer  # noqa: E402

DEFAULT_RESUME = ROOT / "resume_default.txt"
DEFAULT_LOG = ROOT / "decisions.jsonl"
DEFAULT_H1B_DIR = ROOT / "h1b"
DESC_LIMIT = 6000
RESUME_WORD_LIMIT = 2500
INPUT_TOKEN_USD_PER_MILLION = 0.042
FIT_APPLY_MIN = 2.0
PRIORITY_FIT_BOOST = 0.35
DEFENSE_PENALTY = 0.8
DEFAULT_TOP = 10
MIN_PAY_USD = 70000
MIN_DESC_CHARS = 200
CANDIDATE_YEARS = 4.5  # 4 years 6 months

CANDIDATE_BLURB = (
    "AI engineer with 4 years 6 months of total professional experience and an "
    "M.S. in Information Systems (Dec 2025). Strongest work is LLM agents, "
    "agentic workflows, RAG, and AI automation using Python, FastAPI, Supabase, "
    "n8n, and OpenAI/Claude APIs. Weaker / disallowed fits: classic ML research, "
    "hardware/CAD/GPU-infra, voice/telephony AI, data-science-only, "
    "bioinformatics, generic non-AI software/QA, Power Platform/low-code, and "
    "sales/GTM/customer-enablement."
)

VERDICT_INSTRUCTIONS = (
    "Give a decisive APPLY, SKIP, or UNSURE verdict for whether this candidate "
    "should apply. He has 4 years 6 months of experience and is authorized to "
    "work in the US now on STEM OPT (will need sponsorship later). Use UNSURE "
    "only when evidence is genuinely missing or conflicting. Otherwise decide. "
    "SKIP if any of these are true: (1) the job is not locatable in the USA "
    "(any US state or remote-US is OK; India, Germany, Canada, UK, EU, etc. "
    "are not — read location text and the description, not just a search "
    "filter); (2) the minimum required experience is 5 or more years "
    "('5+' skips; '4+' is OK). Extract the strictest minimum that applies "
    "to this candidate from the posting text, not just any structured "
    "years field. If the text states a higher minimum than the structured "
    "field, use the text. For alternatives like 'X+ years, or Y+ with a "
    "PhD / Master's', he has an M.S. but no PhD: use a Master's alternative "
    "if offered, otherwise the non-PhD number; never use a PhD-only path. "
    "If structured and text years conflict and the text is truncated or "
    "unclear, choose UNSURE rather than APPLY. "
    "(3) the level is Staff, Principal, Lead, "
    "Manager, Director, or Architect (Senior is OK only if the minimum is 4 "
    "years or less); (4) a PhD is required; (5) US citizens / US persons only, "
    "security clearance, or no visa sponsorship; (6) staffing agency, C2C, "
    "contract-to-hire repost, or a staffing twin of a role already in his "
    "applications; (7) internship or new-grad class graduating 2027 or later; "
    "(8) the core work is hardware/CAD/GPU-infra, voice/telephony AI, "
    "data-science-only, bioinformatics, generic non-AI software/QA, Power "
    "Platform/low-code, or GTM/sales/customer-enablement; (9) the listed pay "
    "maximum is under $70,000/year; (10) the employer is Wipro; (11) the "
    "posting is closed or expired. Defense, utilities, and government / "
    "federal-contractor roles are allowed but should be scored a bit lower, "
    "not skipped for that reason alone."
)

QUESTIONS = {
    "verdict": Choice(
        instructions=VERDICT_INSTRUCTIONS,
        criteria={
            "APPLY": "The role is in the USA (or remote-US), the strictest applicable min years (from the posting text, including Master's but not PhD-only alternatives) are 4 or less (or a non-senior role with years not stated), the work matches his résumé, and no skip rule applies.",
            "SKIP": "At least one skip rule clearly applies.",
            "UNSURE": "Evidence is missing or conflicting (for example the location could be US or not, a Senior role has no stated minimum years, or structured vs posting-text years conflict and the text is truncated/unclear) and a skip rule cannot be confirmed.",
        },
    ),
    "min_years": Choice(
        instructions=(
            "Extract the strictest minimum years of experience this job requires "
            "of this candidate. Read the posting text; if it states a higher "
            "minimum than any structured years field, use the text. Ignore "
            "preferred or nice-to-have figures and company-history dates. "
            "For alternatives such as 'X+ years, or Y+ with a PhD / Master's': "
            "he has an M.S. but no PhD, so a Master's alternative may be used, "
            "but a PhD-only alternative may not — use the non-PhD number. "
            "Use the stated minimum, not a preferred figure. '4+' or 'at least 4' "
            "is 3-4. '5+', 'at least 5', or a range whose minimum is 5 or higher "
            "(including 5-7) is 5+. If the years language is truncated or "
            "conflicts with the structured field and you cannot tell, choose "
            "not_stated (and verdict UNSURE), not a low guess."
        ),
        criteria={
            "0-2": "Minimum required is 0, 1, or 2 years, or entry/junior with no higher minimum.",
            "3-4": "Minimum required is 3 or 4 years. '4+' and 'at least 4' count as 3-4.",
            "5+": "Minimum required is 5 or more years. '5+' and ranges starting at 5 or higher count as 5+.",
            "not_stated": "The posting does not state a minimum years of experience.",
        },
    ),
    "level": Choice(
        instructions="Seniority based on the title and posting.",
        criteria={
            "entry": "Intern, junior, associate, engineer I, new-grad (not a 2027+ class, which is a separate skip).",
            "mid": "Mid-level, engineer II, or no senior/staff/lead title.",
            "senior": "Senior, Sr., or engineer III individual-contributor (not Staff/Lead/Principal).",
            "staff_plus": "Staff, principal, lead, manager, director, architect, head, or similar.",
        },
    ),
    "usa_location": Choice(
        instructions=(
            "Is this job locatable in the United States? Read the location field "
            "and the posting text. A US state, city, or remote-US/USA-remote is "
            "in the USA. A posting only in India, Germany, Canada, the UK, the "
            "EU, or another non-US country is outside. If both a US and a "
            "non-US site are listed and a US-based hire is clearly possible, "
            "choose usa. If you cannot tell, choose uncertain."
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
    "phd_required": Noul(
        instructions="A PhD is required (not merely preferred).",
    ),
    "staffing_c2c": Noul(
        instructions=(
            "This is a staffing-agency, C2C, or contract-to-hire repost, or it is "
            "the same role already being hired through another firm in his "
            "application list (a staffing twin)."
        ),
    ),
    "intern_or_grad_2027": Noul(
        instructions=(
            "This is an internship, apprenticeship, or a new-grad / university "
            "program for a class graduating in 2027 or later."
        ),
    ),
    "disallowed_domain": Noul(
        instructions=(
            "The core work is hardware/CAD/GPU-infra, voice or telephony AI, "
            "data-science-only or classic ML research, bioinformatics, generic "
            "non-AI software or QA, Power Platform / low-code, or GTM / sales / "
            "customer-enablement — not LLM apps, agentic workflows, RAG, or AI automation."
        ),
    ),
    "low_pay": Noul(
        instructions="The listed maximum pay is under $70,000 per year (or the hourly/monthly equivalent).",
    ),
    "closed_expired": Noul(
        instructions="The posting is closed, expired, or no longer accepting applications.",
    ),
    "defense_utility_gov": Noul(
        instructions=(
            "The employer is primarily a defense contractor, a utility, or a "
            "government / federal agency or federal contractor. This is not a skip "
            "by itself; it only lowers ranking."
        ),
    ),
    "fit": Score(
        instructions=(
            "Judge the CANDIDATE RESUME against this JOB. Score how well the "
            "résumé's real work (not keywords alone) fits the role. "
            f"Candidate context: {CANDIDATE_BLURB}"
        ),
        criteria=[
            "0 Poor: disallowed or unrelated work (hardware/CAD/GPU-infra, voice, data-science-only, bioinformatics, generic SWE/QA, Power Platform, GTM) or no matching experience.",
            "1 Weak: only thin overlap; most requirements sit outside his demonstrated work.",
            "2 Mixed: some LLM, RAG, agent, or AI-automation work is in scope, but a large part leans on a weaker area or is a stretch.",
            "3 Good: core work is LLM applications, agentic workflows, RAG, or AI automation with a Python-like stack, and the résumé shows relevant production work.",
            "4 Strong: closely matches the résumé — LLM agents, RAG, AI automation, Python/FastAPI/Supabase/n8n, OpenAI/Claude APIs — at mid-level, around 4 to 5 years.",
        ],
    ),
}

_HTML_BREAK = re.compile(r"<br\s*/?>", re.I)
_HTML_BLOCK_END = re.compile(r"</(p|div|li|h[1-6]|tr|ul|ol)>", re.I)
_HTML_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"[ \t]+")
_WRAPPER = re.compile(r"</?cursor_untrusted_data(?:_redacted)?[^>]*>", re.I)
_FULL_TEXT = re.compile(r"Full text:\s+(/[^\s]+?\.txt)")
_YES = frozenset({
    "yes", "true", "available", "sponsors", "sponsor", "will_sponsor",
    "willsponsor", "offered", "provided", "offered_sponsorship",
})
_NO = frozenset({
    "no", "false", "not_available", "notavailable", "not_offered", "notoffered",
    "unavailable", "does_not_sponsor", "doesnotsponsor", "no_sponsorship",
    "nosponsorship", "not_sponsored", "notsponsored",
})
_YEARS_SKIP = frozenset({"5+", "5", "6+"})
_STAFF_TITLE = re.compile(
    r"\b(staff|principal|distinguished|fellow|director|architect|"
    r"tech lead|team lead|engineering lead|manager|head of|vice president|\bvp\b|"
    r"chief [a-z])\b",
    re.I,
)
_LEAD_TITLE = re.compile(r"\b(lead|leader)\b", re.I)
_SENIOR_TITLE = re.compile(r"\b(senior|\bsr\.?\b)\b", re.I)
_INTERN_TITLE = re.compile(
    r"\b(intern|internship|apprentice|apprenticeship)\b|"
    r"new college grad 202[7-9]|new college grad 20[3-9]\d|"
    r"class of 202[7-9]|graduat(?:e|ing) 202[7-9]|summer 202[7-9] intern",
    re.I,
)
_DISALLOWED_TITLE = re.compile(
    r"\b(cad|gpu|cuda|asic|rtl|firmware|fpga|telephony|ivr|voice ai|voicebot|"
    r"power platform|powerapps|power apps|low-?code|dynamics 365|"
    r"gtm|go-to-market|sales engineer|customer success|customer enablement|"
    r"bioinformatics|computational biolog|"
    r"qa engineer|quality assurance|sdet)\b",
    re.I,
)
_HARDWARE_TITLE = re.compile(r"\b(hardware infrastructure|cpu cad|gpu infra)\b", re.I)
_STAFFING_TEXT = re.compile(
    r"\b(staffing|recruiting firm|recruitment consultant|c2c|c-to-c|"
    r"corp-?to-?corp|contract-?to-?hire|w2 or c2c|bodieshop)\b",
    re.I,
)
_WIPRO = re.compile(r"\bwipro\b", re.I)
_CLOSED = re.compile(r"\b(no longer accepting|job (has )?expir(?:ed|ed)|posting is closed|this requisition is closed)\b", re.I)

_US_STATE_ABBR = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id", "il",
    "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms", "mo", "mt",
    "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa", "ri",
    "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy", "dc",
}
_US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
    "connecticut", "delaware", "florida", "georgia", "hawaii", "idaho",
    "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
    "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
    "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey",
    "new mexico", "new york", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina",
    "south dakota", "tennessee", "texas", "utah", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming", "district of columbia",
    "puerto rico",
}
_US_CITIES = {
    "new york", "new york city", "nyc", "brooklyn", "manhattan", "san francisco",
    "sf", "bay area", "los angeles", "seattle", "chicago", "austin", "dallas",
    "houston", "atlanta", "boston", "denver", "miami", "philadelphia", "phoenix",
    "san jose", "san diego", "santa clara", "sunnyvale", "mountain view",
    "palo alto", "redwood city", "menlo park", "irvine", "seattle", "bellevue",
    "redmond", "portland", "minneapolis", "detroit", "charlotte", "raleigh",
    "nashville", "memphis", "orlando", "tampa", "pittsburgh", "baltimore",
    "washington", "arlington", "mclean", "reston", "herndon", "horsham",
    "naperville", "waltham", "santa monica", "chillicothe", "whitestown",
    "wadsworth", "north chicago", "texas city", "mesa", "louisville",
}
_FOREIGN_MARKERS = {
    "india", "indian", "hyderabad", "bengaluru", "bangalore", "chennai",
    "mumbai", "pune", "noida", "gurgaon", "gurugram", "delhi", "ind",
    "canada", "canadian", "toronto", "vancouver", "montreal", "ottawa",
    "germany", "german", "berlin", "munich", "münchen", "frankfurt", "hamburg",
    "united kingdom", "uk", "england", "scotland", "wales", "london", "gb",
    "denmark", "copenhagen", "finland", "helsinki", "sweden", "stockholm",
    "norway", "oslo", "netherlands", "amsterdam", "france", "paris", "ireland",
    "dublin", "spain", "madrid", "italy", "rome", "milan", "switzerland",
    "zurich", "australia", "sydney", "melbourne", "singapore", "japan", "tokyo",
    "korea", "seoul", "china", "shanghai", "beijing", "brazil", "colombia",
    "medellin", "mexico", "poland", "warsaw", "israel", "tel aviv", "uae",
    "dubai", "estonia", "portugal", "lisbon", "austria", "belgium", "czech",
    "romania", "philippines", "vietnam", "taiwan", "hong kong",
}
_FOREIGN_CODES = {"in", "ind", "de", "ger", "ca", "can", "gb", "uk", "dk", "fi", "se", "no", "nl", "fr", "ie", "es", "it", "ch", "au", "sg", "jp", "kr", "cn", "br", "co", "mx", "pl", "il", "ae", "pt", "at", "be", "cz", "ro", "ph", "vn", "tw", "hk"}
# "CA" is California in US addresses; only treat as Canada when paired with Canada words or as a country token "Canada, CA" is messy. Don't use CA as foreign code alone.
_FOREIGN_CODES.discard("ca")
_FOREIGN_CODES.discard("in")  # Indiana vs India; require "india" or "ind" or city
_FX_TO_USD = {
    "USD": 1.0, "CAD": 0.73, "GBP": 1.27, "EUR": 1.08, "AUD": 0.65, "INR": 0.012,
}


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


def load_resume(path: Path) -> str:
    if not path.is_file():
        raise SystemExit(f"Resume file not found: {path}")
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    drop = re.compile(
        r"(?i)^(ssn|social security|date of birth|dob|phone|tel|address|street|zip|zip code)\s*:"
    )
    kept = [line for line in text.splitlines() if not drop.match(line.strip())]
    return trim_words("\n".join(kept).strip(), RESUME_WORD_LIMIT)


def read_tool_text(path: Path, _seen: set[str] | None = None) -> str:
    seen = _seen or set()
    key = str(path.resolve()) if path.exists() else str(path)
    if key in seen:
        return path.read_text(encoding="utf-8", errors="replace")
    seen.add(key)
    text = path.read_text(encoding="utf-8", errors="replace")
    truncated = ("omitted" in text and "Full text:" in text) or "[truncated:" in text
    match = _FULL_TEXT.search(text)
    if truncated and match:
        alt = Path(match.group(1))
        if alt.is_file():
            return read_tool_text(alt, seen)
    return text


def _json_objects(text: str) -> list[Any]:
    text = _WRAPPER.sub("", text)
    if "Structured content" in text:
        head, tail = text.split("Structured content", 1)
        objects = _json_objects(head)
        if not objects:
            objects.extend(_json_objects(tail))
        return objects
    objects = []
    decoder = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] not in "{[":
            i += 1
        if i >= n:
            break
        try:
            value, end = decoder.raw_decode(text, i)
        except json.JSONDecodeError:
            i += 1
            continue
        objects.append(value)
        i = end
    return objects


def _unwrap_result(obj: Any) -> Any:
    if isinstance(obj, dict) and "result" in obj and "tool" in obj:
        return obj["result"]
    return obj


def _company_name(job: dict[str, Any]) -> str:
    if job.get("companyName"):
        return str(job["companyName"]).strip()
    company = job.get("company")
    if isinstance(company, dict):
        return str(company.get("name") or "").strip()
    if isinstance(company, str) and company and "·" not in company and not company.lower().startswith("hq in"):
        return company.strip()
    return str(job.get("company") or "").strip() if not isinstance(job.get("company"), dict) else ""


def _location(job: dict[str, Any]) -> str:
    loc = job.get("location")
    if isinstance(loc, list):
        return ", ".join(str(x) for x in loc if x)
    if loc:
        return str(loc).strip()
    locs = job.get("locations") or []
    if isinstance(locs, list):
        return ", ".join(str(x) for x in locs if x)
    return ""


def _locations_list(job: dict[str, Any]) -> list[str]:
    locs = job.get("locations")
    if isinstance(locs, list) and locs:
        return [str(x) for x in locs if x]
    loc = job.get("location")
    if isinstance(loc, list):
        return [str(x) for x in loc if x]
    if loc:
        return [str(loc)]
    return []


def _tsenta_from_job(job: dict[str, Any]) -> dict[str, Any]:
    raw = job.get("tsenta_sponsorship")
    company = job.get("company") if isinstance(job.get("company"), dict) else {}
    if isinstance(raw, dict) and raw:
        return {
            "sponsorship": raw.get("sponsorship", job.get("sponsorship")),
            "citizen_only": raw.get("citizen_only", raw.get("citizenOnly", job.get("citizenOnly"))),
            "clearance_required": raw.get(
                "clearance_required", raw.get("clearanceRequired", job.get("clearanceRequired"))
            ),
            "h1b_sponsor": raw.get("h1b_sponsor", raw.get("h1bSponsor", (company or {}).get("h1bSponsor"))),
            "h1b": raw.get("h1b", (company or {}).get("h1b")),
        }
    return {
        "sponsorship": job.get("sponsorship"),
        "citizen_only": job.get("citizenOnly"),
        "clearance_required": job.get("clearanceRequired"),
        "h1b_sponsor": company.get("h1bSponsor") if company else None,
        "h1b": company.get("h1b") if company else None,
    }


def _company_segment(job: dict[str, Any]) -> str | None:
    company = job.get("company")
    if isinstance(company, dict) and company.get("segment"):
        return str(company["segment"])
    line = ""
    if isinstance(company, dict):
        line = str(company.get("line") or "")
    elif isinstance(company, str):
        line = company
    if re.search(r"staffing agency", line, re.I):
        return "staffing_agency"
    return None


def normalize_job(job: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(job, dict):
        return None
    if "listingId" in job and "jobTitle" in job and "description" not in job:
        return None
    title = str(job.get("title") or job.get("jobTitle") or "").strip()
    company = _company_name(job)
    if not title and not company:
        return None
    job_id = str(job.get("id") or job.get("listingId") or job.get("jobId") or "").strip() or None
    url = str(job.get("url") or job.get("applicationUrl") or "").strip() or None
    description = job.get("description") or job.get("jobDescription") or ""
    return {
        "id": job_id,
        "url": url,
        "company": company,
        "title": title,
        "location": _location(job),
        "locations": _locations_list(job),
        "description": description if isinstance(description, str) else str(description or ""),
        "tsenta_sponsorship": _tsenta_from_job(job),
        "yearsOfExperienceMin": job.get("yearsOfExperienceMin"),
        "yearsOfExperienceMax": job.get("yearsOfExperienceMax"),
        "salaryMin": job.get("salaryMin"),
        "salaryMax": job.get("salaryMax"),
        "salaryCurrency": job.get("salaryCurrency"),
        "salaryPeriod": job.get("salaryPeriod"),
        "jobType": job.get("jobType"),
        "seniorityLevel": job.get("seniorityLevel"),
        "employmentType": job.get("employmentType"),
        "workplaceType": job.get("workplaceType"),
        "company_segment": _company_segment(job),
        "company_line": (job.get("company") or {}).get("line") if isinstance(job.get("company"), dict) else None,
        "internTerms": job.get("internTerms") or [],
        "graduationEligibility": job.get("graduationEligibility"),
    }


def jobs_from_obj(obj: Any) -> list[dict[str, Any]]:
    obj = _unwrap_result(obj)
    jobs: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict) and "jobs" in item:
                jobs.extend(jobs_from_obj(item))
            else:
                rec = normalize_job(item) if isinstance(item, dict) else None
                if rec:
                    jobs.append(rec)
        return jobs
    if not isinstance(obj, dict):
        return []
    if "jobs" in obj and isinstance(obj["jobs"], list):
        for item in obj["jobs"]:
            rec = normalize_job(item)
            if rec:
                jobs.append(rec)
        return jobs
    if "postings" in obj and isinstance(obj["postings"], list):
        return jobs_from_obj(obj["postings"])
    rec = normalize_job(obj)
    return [rec] if rec else []


def load_postings(paths: list[str]) -> list[dict[str, Any]]:
    if not paths:
        return merge_jobs([j for obj in _json_objects(sys.stdin.read()) for j in jobs_from_obj(obj)])
    collected = []
    for item in paths:
        path = Path(item)
        if not path.is_file():
            raise SystemExit(f"Input file not found: {path}")
        for obj in _json_objects(read_tool_text(path)):
            collected.extend(jobs_from_obj(obj))
    return merge_jobs(collected)


def merge_jobs(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for job in jobs:
        key = str(job.get("id") or job.get("url") or f"{job.get('company')}|{job.get('title')}")
        if key not in by_key:
            by_key[key] = job
            order.append(key)
            continue
        existing = by_key[key]
        if len(job.get("description") or "") > len(existing.get("description") or ""):
            merged = {**existing, **job}
            if existing.get("tsenta_sponsorship") and not (merged.get("tsenta_sponsorship") or {}).get("h1b"):
                merged["tsenta_sponsorship"] = {
                    **(existing.get("tsenta_sponsorship") or {}),
                    **(merged.get("tsenta_sponsorship") or {}),
                }
            by_key[key] = merged
        else:
            for field in (
                "company_segment", "salaryMax", "salaryMin", "salaryCurrency",
                "salaryPeriod", "yearsOfExperienceMin", "jobType", "seniorityLevel",
            ):
                if existing.get(field) in (None, "", [],) and job.get(field) not in (None, "", [],):
                    existing[field] = job[field]
            if (job.get("tsenta_sponsorship") or {}).get("h1b") and not (existing.get("tsenta_sponsorship") or {}).get("h1b"):
                existing["tsenta_sponsorship"] = {
                    **(existing.get("tsenta_sponsorship") or {}),
                    **(job.get("tsenta_sponsorship") or {}),
                }
    return [by_key[k] for k in order]


def _norm_url(url: str | None) -> str:
    if not url:
        return ""
    try:
        parts = urlparse(url.strip())
        return urlunparse((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", "", ""))
    except Exception:
        return url.strip().lower().rstrip("/")


def _norm_name(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def applications_from_obj(obj: Any) -> list[dict[str, Any]]:
    obj = _unwrap_result(obj)
    if isinstance(obj, dict) and "applications" in obj:
        return [a for a in obj["applications"] if isinstance(a, dict)]
    if isinstance(obj, list):
        rows = []
        for item in obj:
            if isinstance(item, dict) and "applications" in item:
                rows.extend(applications_from_obj(item))
            elif isinstance(item, dict) and (item.get("listingId") or item.get("jobTitle") or item.get("applicationId")):
                rows.append(item)
        return rows
    return []


def load_exclusions(paths: list[str]) -> tuple[set[str], dict[str, Any]]:
    keys: set[str] = set()
    companies: set[str] = set()
    title_locs: set[tuple[str, str]] = set()
    titles: set[str] = set()
    rows = 0
    summaries: list[str] = []
    for item in paths:
        path = Path(item)
        if not path.is_file():
            raise SystemExit(f"Exclude file not found: {path}")
        for obj in _json_objects(read_tool_text(path)):
            for app in applications_from_obj(obj):
                rows += 1
                for value in (app.get("listingId"), app.get("id"), app.get("jobId")):
                    if value:
                        keys.add(str(value).strip())
                url = _norm_url(app.get("url") or app.get("applicationUrl"))
                if url:
                    keys.add("url:" + url)
                company = _norm_name(app.get("companyName") or app.get("company"))
                title = _norm_name(app.get("jobTitle") or app.get("title"))
                loc = _norm_name(
                    ", ".join(app.get("locations") or []) if isinstance(app.get("locations"), list)
                    else (app.get("location") or "")
                )
                if company:
                    companies.add(company)
                if company and title:
                    keys.add(f"ct:{company}|{title}")
                if title:
                    titles.add(title)
                    title_locs.add((title, loc))
                if company and title:
                    summaries.append(f"{app.get('companyName') or company} — {app.get('jobTitle') or title}")
    return keys, {
        "application_rows": rows,
        "companies": companies,
        "titles": titles,
        "title_locs": title_locs,
        "summaries": summaries[:80],
    }


def is_excluded(job: dict[str, Any], keys: set[str]) -> bool:
    if not keys:
        return False
    if job.get("id") and str(job["id"]) in keys:
        return True
    url = _norm_url(job.get("url"))
    if url and ("url:" + url) in keys:
        return True
    company = _norm_name(job.get("company"))
    title = _norm_name(job.get("title"))
    return bool(company and title and f"ct:{company}|{title}" in keys)


_COMMON_TITLES = {
    "machine learning engineer", "ai engineer", "software engineer",
    "data engineer", "data scientist", "software developer",
}

def is_staffing_twin(job: dict[str, Any], excl: dict[str, Any]) -> bool:
    """Same role already applied, via a staffing firm or an obvious repost twin."""
    title = _norm_name(job.get("title"))
    loc = _norm_name(job.get("location"))
    company = _norm_name(job.get("company"))
    if not title or company in (excl.get("companies") or set()):
        return False
    staffing = job.get("company_segment") == "staffing_agency" or looks_like_staffing(job)
    title_locs = excl.get("title_locs") or set()
    same_title_loc = (title, loc) in title_locs
    # Staffing firm posting a title he already applied to.
    if staffing and title in (excl.get("titles") or set()):
        return True
    # Obvious repost: identical uncommon (or junior) title + same city, different company.
    if same_title_loc:
        if staffing:
            return True
        if title not in _COMMON_TITLES:
            return True
        if re.search(r"\b(junior|jr\.?|entry|associate|intern)\b", title):
            return True
    return False


def looks_like_staffing(job: dict[str, Any]) -> bool:
    if job.get("company_segment") == "staffing_agency":
        return True
    blob = " ".join(
        str(x or "")
        for x in (job.get("company"), job.get("company_line"), job.get("title"), job.get("description", "")[:1500])
    )
    return bool(_STAFFING_TEXT.search(blob))


def print_ids(jobs: list[dict[str, Any]]) -> int:
    ids = [j["id"] for j in jobs if j.get("id")]
    print(json.dumps({
        "count": len(jobs),
        "with_id": len(ids),
        "with_description": sum(1 for j in jobs if (j.get("description") or "").strip()),
        "ids": ids,
    }, ensure_ascii=False))
    return 0 if ids else 1


def location_of(posting: dict[str, Any]) -> str:
    return str(posting.get("location") or "").strip()


def classify_tsenta_sponsorship(value: Any) -> str:
    if value is True:
        return "yes"
    if value is False:
        return "no"
    if value is None:
        return "absent"
    key = re.sub(r"[\s\-]+", "_", str(value).strip().lower())
    if key in _YES:
        return "yes"
    if key in _NO:
        return "no"
    return "absent"


def tsenta_signals(posting: dict[str, Any]) -> dict[str, Any]:
    raw = posting.get("tsenta_sponsorship") or {}
    if not isinstance(raw, dict):
        raw = {}
    sponsorship = raw.get("sponsorship", posting.get("sponsorship"))
    citizen = raw.get("citizen_only", raw.get("citizenOnly", posting.get("citizenOnly")))
    clearance = raw.get(
        "clearance_required", raw.get("clearanceRequired", posting.get("clearanceRequired"))
    )
    h1b_sponsor = raw.get("h1b_sponsor", raw.get("h1bSponsor"))
    h1b = raw.get("h1b")
    if h1b_sponsor is None and isinstance(h1b, dict) and h1b.get("lcaCount"):
        h1b_sponsor = True
    return {
        "sponsorship": sponsorship if sponsorship is not None else None,
        "sponsorship_label": classify_tsenta_sponsorship(sponsorship),
        "citizen_only": bool(citizen) if citizen is not None else None,
        "clearance_required": bool(clearance) if clearance is not None else None,
        "h1b_sponsor": h1b_sponsor if h1b_sponsor is not None else None,
        "h1b": h1b if isinstance(h1b, dict) else None,
    }


def _to_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return None


def annual_pay_max_usd(posting: dict[str, Any]) -> float | None:
    raw = _to_float(posting.get("salaryMax") or posting.get("salaryMin"))
    if raw is None:
        return None
    # If only min is present we still treat it as a ceiling check only when max exists.
    if posting.get("salaryMax") in (None, ""):
        raw = _to_float(posting.get("salaryMax"))
        if raw is None:
            return None
    currency = str(posting.get("salaryCurrency") or "USD").upper()
    usd = raw * _FX_TO_USD.get(currency, 1.0)
    period = str(posting.get("salaryPeriod") or "yearly").lower()
    if period in {"year", "yearly", "annual", "annually"}:
        return usd
    if period in {"month", "monthly"}:
        return usd * 12
    if period in {"week", "weekly"}:
        return usd * 52
    if period in {"day", "daily"}:
        return usd * 260
    if period in {"hour", "hourly"}:
        return usd * 2080
    return usd


def _has_foreign_marker(low: str) -> bool:
    return any(re.search(rf"\b{re.escape(m)}\b", low) for m in _FOREIGN_MARKERS)


def _has_us_country(low: str) -> bool:
    return bool(re.search(r"\b(united states|usa|u\.s\.a\.?|u\.s\.)\b", low))


def _has_us_place(low: str) -> bool:
    if _has_us_country(low):
        return True
    if any(re.search(rf"\b{re.escape(s)}\b", low) for s in _US_STATES):
        return True
    if any(re.search(rf"\b{re.escape(city)}\b", low) for city in _US_CITIES):
        return True
    # State abbreviation only in a US-style "City, ST" pattern, and not in a foreign string.
    return bool(re.search(r",\s*([a-z]{2})\b", low) and re.search(
        r",\s*(" + "|".join(_US_STATE_ABBR) + r")\b", low
    ) and not _has_foreign_marker(low))


def classify_one_location(text: str) -> str:
    low = re.sub(r"[./;|]+", ",", (text or "").lower())
    low = re.sub(r"\s+", " ", low).strip()
    if not low:
        return "uncertain"
    if re.search(r"\b(remote[ -]?usa|usa[ -]?remote|remote[ -]?us\b|us[ -]?remote|remote[ -]united states|united states[ -]remote)\b", low):
        return "remote_us"
    foreign = _has_foreign_marker(low)
    # Country codes that conflict with US states (DE, etc.) only count with a foreign place.
    tokens = [tok for tok in re.split(r"[^a-z]+", low) if tok]
    if any(tok in _FOREIGN_CODES for tok in tokens) and foreign:
        foreign = True
    elif any(tok in {"gb", "uk", "de", "ind"} for tok in tokens) and not _has_us_country(low):
        # "Berlin, DE, GB" has no "united states" — treat as abroad even if DE=Delaware
        if foreign or any(tok in {"gb", "uk", "ind"} for tok in tokens):
            foreign = True
    us = _has_us_place(low)
    remote = bool(re.search(r"\bremote\b", low))
    if us and not foreign:
        return "remote_us" if remote and not any(re.search(rf"\b{re.escape(s)}\b", low) for s in _US_STATES) and not re.search(
            r",\s*(" + "|".join(_US_STATE_ABBR) + r")\b", low
        ) else "usa"
    if us and foreign:
        return "usa"  # a US site is listed alongside a foreign one
    if foreign:
        return "outside_us"
    if remote:
        return "uncertain"
    return "uncertain"


def classify_location_strings(parts: list[str]) -> str:
    """Return usa, remote_us, outside_us, or uncertain from structured location text."""
    if not parts:
        return "uncertain"
    labels = [classify_one_location(p) for p in parts if str(p).strip()]
    if not labels:
        return "uncertain"
    if any(x in {"usa", "remote_us"} for x in labels) and any(x == "outside_us" for x in labels):
        return "usa"
    if any(x == "usa" for x in labels):
        return "usa"
    if any(x == "remote_us" for x in labels) and not any(x == "outside_us" for x in labels):
        return "remote_us"
    if all(x == "outside_us" for x in labels):
        return "outside_us"
    if any(x == "outside_us" for x in labels) and not any(x in {"usa", "remote_us"} for x in labels):
        return "outside_us"
    return "uncertain"


def title_is_staff_plus(title: str) -> bool:
    if _STAFF_TITLE.search(title or ""):
        return True
    # Bare "Lead" / "Leader" in the title (AI Knowledge Development Lead, Staff ... already caught)
    return bool(_LEAD_TITLE.search(title or ""))


def title_is_senior(title: str) -> bool:
    return bool(_SENIOR_TITLE.search(title or "")) and not title_is_staff_plus(title)


# --- posting-text years extraction (overrides Tsenta structured min if higher) ---
_WORD_TO_NUM = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15,
}
_NUM = r"(?:\d{1,2}(?:\.\d)?|" + "|".join(_WORD_TO_NUM) + r")"

_YEARS_MENTION = re.compile(
    r"(?:(?:at\s+least|minimum(?:\s+of)?|min(?:imum)?\.?|no\s+less\s+than)\s+)?"
    r"(?P<n1>" + _NUM + r")"
    r"(?:\s*(?:\+|plus))?"
    r"(?:\s*(?:to|-|–|—|/)\s*(?P<n2>" + _NUM + r")(?:\s*(?:\+|plus))?)?"
    r"(?:\s*(?:\+|plus|\bor\s+more\b))?"
    r"\s*(?:years?|yrs\.?)"
    r"(?:\s*(?:\+|plus|\bor\s+more\b))?",
    re.I,
)

_EXPERIENCE_NEAR = re.compile(
    r"experience|experienced|professional|programming|industry|"
    r"hands-?on|relevant|related|work(?:ing)?\s+experience|"
    r"software|engineering|developer|data(?:\s+science)?|machine\s+learning|"
    r"in\s+(?:a\s+)?(?:similar|related|relevant)",
    re.I,
)

_NOISE_NEAR = re.compile(
    r"(?:for\s+(?:over|more\s+than)|over\s+(?:the\s+past\s+)?)"
    r"|years?\s+ago"
    r"|(?:fixed\s+)?term\s+appointment"
    r"|year\s+(?:fixed\s+)?term"
    r"|years?\s+of\s+(?:age|history|service|innovation|scientific\s+rigor|product(?:ion)?\s+and)"
    r"|must\s+be\s+" + _NUM + r"\s+years?"
    r"|warranty|anniversary|old\b"
    r"|year\s+(?:data|moat|legacy|heritage|track\s+record)"
    r"|parental\s+leave|paid\s+time\s+off|vacation",
    re.I,
)

_PREFERRED_NEAR = re.compile(
    r"\b(preferred|preferably|nice\s+to\s+have|a\s+plus\b|bonus|ideally|"
    r"plus\s+if|desired|good\s+to\s+have)\b",
    re.I,
)

_PHD = re.compile(r"\b(ph\.?d\.?|doctorate|doctoral)\b", re.I)
_MS = re.compile(r"\b(master'?s|master\s+degree|m\.s\.|ms\s+degree|\bmba\b)\b", re.I)
_BS = re.compile(r"\b(bachelor'?s|bachelor\s+degree|b\.s\.|bs\s+degree|ba\s+degree)\b", re.I)

_WITH_DEGREE = re.compile(
    r"\b(?:with|holding|plus)\s+(?:a |an )?"
    r"(?P<deg>ph\.?d\.?|doctorate|doctoral|master'?s|master\s+degree|m\.s\.|ms\s+degree|mba|"
    r"bachelor'?s|bachelor\s+degree|b\.s\.|bs\s+degree)\b",
    re.I,
)
_DEGREE_THEN_YEARS = re.compile(
    r"\b(?P<deg>ph\.?d\.?|doctorate|doctoral|master'?s|master\s+degree|m\.s\.|ms\s+degree|mba|"
    r"bachelor'?s|bachelor\s+degree|b\.s\.|bs\s+degree)"
    r"(?:\s+degree)?(?:\s+in\s+[^,;]{0,50})?"
    r"\s*(?:,\s*)?(?:and|&|plus|with)\s+"
    r"(?:at\s+least\s+|a\s+minimum\s+of\s+)?"
    r"(?P<n1>" + _NUM + r")\s*(?:\+|plus)?\s*(?:years?|yrs)",
    re.I,
)

_INCOMPLETE_YEARS_TAIL = re.compile(
    r"(?:at\s+least|minimum(?:\s+of)?|min(?:imum)?\.?|no\s+less\s+than|\d{1,2}\+|or\s+(?:a\s+)?)"
    r"\s*(?:years?\s+of\s+exp|years?\s+experience|years?\s+with\s+a\s*ph|years?\s*)?(?:…|\.\.\.)?\s*$",
    re.I,
)


def _to_year_num(token: str | None) -> float | None:
    if token is None:
        return None
    raw = token.strip().lower()
    if raw in _WORD_TO_NUM:
        return float(_WORD_TO_NUM[raw])
    try:
        return float(raw)
    except ValueError:
        return None


def years_bucket(n: float | int | None) -> str:
    if n is None:
        return "not_stated"
    if float(n) >= 5:
        return "5+"
    if float(n) <= 2:
        return "0-2"
    return "3-4"


def description_truncated(plain: str, raw: str | None = None) -> bool:
    text = (plain or "").rstrip()
    if not text:
        return False
    if text.endswith(("…", "...")):
        return True
    src_len = len(raw) if raw else len(plain or "")
    if src_len >= 2990 or len(text) >= 2900:
        if not re.search(r'[.!?]["\')\]]?$', text):
            return True
    return False


def _degree_kind(token: str | None) -> str | None:
    if not token:
        return None
    if _PHD.search(token):
        return "phd"
    if _MS.search(token):
        return "masters"
    if _BS.search(token):
        return "bachelors"
    return None


def _candidate_can_use(degree: str | None) -> bool:
    # He has an M.S. (and implicit bachelor's path). No PhD.
    return degree in {None, "bachelors", "masters"}


def _looks_preferred(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 90): start]
    if _PREFERRED_NEAR.search(window):
        return True
    # "Preferred Qualifications" header before this mention, without a later
    # "Minimum/Basic/Required Qualifications" in between.
    header = text[max(0, start - 600): start]
    pref = list(re.finditer(
        r"preferred\s+qualifications|nice(?:\s+to|\s+[-])?\s*have(?:\s+qualifications)?",
        header, re.I,
    ))
    req = list(re.finditer(
        r"(?:minimum|basic|required|must[- ]have)\s+qualifications",
        header, re.I,
    ))
    if pref and (not req or pref[-1].start() > req[-1].start()):
        return True
    return False


def _looks_noise(text: str, start: int, end: int) -> bool:
    # Only this mention — a wide window would also kill a later real
    # requirement after "for over 20 years" of company history.
    prefix = text[max(0, start - 24): start]
    suffix = text[end: min(len(text), end + 24)]
    span = text[start: min(len(text), end + 24)]
    if re.search(r"(?:for\s+)?(?:over|more\s+than|the\s+past)\s*$", prefix, re.I):
        return True
    if re.search(r"^\s*(?:ago|old\b|warranty|anniversary)", suffix, re.I):
        return True
    if re.search(r"year(?:s)?\s+(?:fixed\s+)?term|(?:fixed\s+)?term\s+appointment", span, re.I):
        return True
    if re.search(r"^\s+(?:data|moat|legacy|heritage|track\s+record)", suffix, re.I):
        return True
    if re.search(r"must\s+be\s+$|years?\s+of\s+age$", prefix + span[:20], re.I):
        return True
    return False


def _has_experience_context(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 40): min(len(text), end + 80)]
    return bool(_EXPERIENCE_NEAR.search(window))


def _degree_for_span(text: str, start: int, end: int) -> str | None:
    # Prefer a tight "with a PhD/Master's" attached to this mention.
    # Do not look across an "or" — that belongs to a sibling alternative.
    after = text[end: min(len(text), end + 80)]
    cut = re.search(r"\bor\b", after, re.I)
    if cut:
        after = after[:cut.start()]
    m = _WITH_DEGREE.search(after)
    if m:
        return _degree_kind(m.group("deg"))
    before = text[max(0, start - 80): start]
    cut = re.search(r"\bor\b", before, re.I)
    if cut:
        before = before[cut.end():]
    m = _WITH_DEGREE.search(before)
    if m:
        return _degree_kind(m.group("deg"))
    pre = text[max(0, start - 100): end + 5]
    for m2 in _DEGREE_THEN_YEARS.finditer(pre):
        abs_n1 = max(0, start - 100) + m2.start("n1")
        if abs(abs_n1 - start) <= 20:
            return _degree_kind(m2.group("deg"))
    return None


def parse_text_years(plain: str, raw: str | None = None) -> dict[str, Any]:
    """Extract the minimum years that apply to this candidate from posting text.

    PhD-only alternatives are ignored (he has no PhD). A Master's alternative
    may be used (he has an M.S.). Preferred / company-history figures are ignored.
    """
    text = (plain or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    raw_n = (raw or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"') if raw else raw
    truncated = description_truncated(text, raw_n if raw else raw)
    mentions: list[dict[str, Any]] = []

    for match in _YEARS_MENTION.finditer(text):
        n1 = _to_year_num(match.group("n1"))
        if n1 is None or n1 > 20 or n1 < 1:
            continue
        # "15 year data moat" / "20 year history" — singular "year" counts only
        # when it is "year of experience" (not marketing copy).
        if re.search(r"\byear\b", match.group(0), re.I) and not re.search(r"\byears\b|\byrs\b", match.group(0), re.I):
            after = text[match.end(): min(len(text), match.end() + 40)]
            if not re.search(r"^\s*(?:of\s+)?(?:relevant\s+|professional\s+|work\s+)?experience", after, re.I):
                continue
        if _looks_noise(text, match.start(), match.end()):
            continue
        if not _has_experience_context(text, match.start(), match.end()):
            # "minimum of 4 years" still counts even without the word experience.
            # "or 4+ years with a PhD" often omits "experience".
            lead = text[max(0, match.start() - 30): match.start()]
            after = text[match.end(): min(len(text), match.end() + 50)]
            if not (
                re.search(r"at\s+least|minimum|min(?:imum)?\.?|no\s+less\s+than", lead, re.I)
                or re.search(r"\bwith\s+(?:a |an )?(?:ph\.?d|doctorate|master)", after, re.I)
                or re.search(r"\bor\b", lead, re.I)
            ):
                continue
        if _looks_preferred(text, match.start(), match.end()):
            continue
        mentions.append({
            "years": n1,  # range lower bound
            "n2": _to_year_num(match.group("n2")),
            "start": match.start(),
            "end": match.end(),
            "degree": _degree_for_span(text, match.start(), match.end()),
            "snippet": text[max(0, match.start() - 20): min(len(text), match.end() + 60)].replace("\n", " ").strip(),
        })

    # Degree-then-years forms not already captured
    for match in _DEGREE_THEN_YEARS.finditer(text):
        n1 = _to_year_num(match.group("n1"))
        if n1 is None or n1 > 20:
            continue
        if _looks_preferred(text, match.start(), match.end()) or _looks_noise(text, match.start(), match.end()):
            continue
        already = any(abs(m["start"] - match.start("n1")) < 5 for m in mentions)
        if already:
            continue
        mentions.append({
            "years": n1,
            "n2": None,
            "start": match.start(),
            "end": match.end(),
            "degree": _degree_kind(match.group("deg")),
            "snippet": match.group().replace("\n", " ").strip(),
        })

    # Group OR-alternatives: mentions in the same sentence / within 200 chars with 'or' between.
    used = set()
    groups: list[list[dict[str, Any]]] = []
    for i, m in enumerate(mentions):
        if i in used:
            continue
        group = [m]
        used.add(i)
        for j, n in enumerate(mentions):
            if j in used:
                continue
            lo = min(x["start"] for x in group)
            hi = max(x["end"] for x in group)
            if n["start"] - hi > 200 or lo - n["end"] > 200:
                continue
            a, b = (hi, n["start"]) if n["start"] >= hi else (n["end"], lo)
            between = text[a:b]
            or_join = re.search(r"\bor\b", between, re.I)
            # "Bachelor's with 9 years, Master's with 8, or PhD with 4"
            degree_list = (
                n.get("degree")
                and any(x.get("degree") for x in group)
                and len(between) <= 80
                and re.search(r",|\bor\b", between, re.I)
            )
            if or_join or degree_list:
                group.append(n)
                used.add(j)
        groups.append(group)

    applicable: float | None = None
    snippets: list[str] = []
    paths: list[dict[str, Any]] = []
    for group in groups:
        usable = [x for x in group if _candidate_can_use(x["degree"])]
        paths.extend({"years": x["years"], "degree": x["degree"]} for x in group)
        snippets.append(" | ".join(x["snippet"] for x in group)[:240])
        if not usable:
            # Only a PhD path was listed in this alternative group.
            continue
        best = min(x["years"] for x in usable)
        # Among independent (non-OR) requirements, the stricter (higher) floor wins.
        # Inside an OR group we already took the best path he can use.
        if applicable is None:
            applicable = best
        else:
            # If this group was a true OR with the previous, we already merged.
            # Independent requirements: take the max floor.
            applicable = max(applicable, best)

    # Independent groups already combined via max. But wait: I treated every
    # group independently and took max(best_of_group). Good for
    # "5+ years of Python and 3+ years of ML" → 5.
    # For a single OR group, max of one value is that value. Good.

    unclear = False
    if truncated:
        tail = text[-180:]
        if _INCOMPLETE_YEARS_TAIL.search(tail) or re.search(
            r"\bor\s+(?:at\s+least\s+)?(?:\d{1,2}\+?\s*)?(?:years?)?\s*(?:experience\s*)?(?:with\s+a?\s*)?$",
            tail, re.I,
        ):
            # Incomplete alternative at the cut. If we already parsed a complete
            # OR group including that start, do not flag unclear.
            if applicable is None or not groups:
                unclear = True
            else:
                last = max(m["end"] for m in mentions) if mentions else 0
                if last > len(text) - 40 and re.search(r"\bor\b", text[last:], re.I):
                    unclear = True

    return {
        "applicable": applicable,
        "bucket": years_bucket(applicable) if applicable is not None else ("unclear" if unclear else "not_stated"),
        "snippets": snippets,
        "unclear": unclear,
        "truncated": truncated,
        "paths": paths,
    }

def precheck(posting: dict[str, Any], tsenta: dict[str, Any], excl: dict[str, Any] | None) -> dict[str, Any]:
    """Cheap structured-field and posting-text skips. Returns verdict SKIP/UNSURE or None."""
    reasons: list[str] = []
    title = posting.get("title") or ""
    company = posting.get("company") or ""
    loc_class = classify_location_strings(posting.get("locations") or [posting.get("location") or ""])
    ymin = posting.get("yearsOfExperienceMin")
    try:
        ymin_n = int(ymin) if ymin is not None else None
    except (TypeError, ValueError):
        ymin_n = None
    pay = annual_pay_max_usd(posting)
    desc = posting.get("description") or ""
    plain = strip_html(desc).strip()
    text_y = parse_text_years(plain, desc)
    # Text overrides structured years only when it is higher.
    years_effective = ymin_n
    years_source = "Tsenta structured" if ymin_n is not None else None
    if text_y.get("applicable") is not None:
        if years_effective is None or text_y["applicable"] > years_effective:
            years_effective = text_y["applicable"]
            years_source = "posting text"
    years_label = years_bucket(years_effective) if years_effective is not None else "not_stated"

    def out(verdict: str | None, code: str = "", why: list[str] | None = None) -> dict[str, Any]:
        return {
            "verdict": verdict,
            "code": code,
            "reasons": list(why or reasons),
            "loc_class": loc_class,
            "pay": pay,
            "text_years": text_y,
            "years_effective": years_effective,
            "years_label": years_label if verdict != "SKIP" or code != "years_5+" else (years_bucket(years_effective) if years_effective is not None else "5+"),
            "years_source": years_source,
        }

    if _WIPRO.search(company):
        return out("SKIP", "wipro", ["employer is Wipro"])
    if loc_class == "outside_us":
        return out("SKIP", "location", [f"location is outside the USA ({location_of(posting) or 'see locations'})"])
    if tsenta.get("citizen_only") is True or tsenta.get("clearance_required") is True or tsenta.get("sponsorship_label") == "no":
        parts = []
        if tsenta.get("sponsorship_label") == "no":
            parts.append(f"Tsenta sponsorship={tsenta.get('sponsorship')}")
        if tsenta.get("citizen_only") is True:
            parts.append("Tsenta citizenOnly=true")
        if tsenta.get("clearance_required") is True:
            parts.append("Tsenta clearanceRequired=true")
        return out("SKIP", "no_sponsor", ["explicit no-sponsorship / citizen / clearance: " + "; ".join(parts)])
    if years_effective is not None and years_effective >= 5:
        snippet = (text_y.get("snippets") or [""])[0][:160]
        if years_source == "posting text":
            why = (
                f"posting text requires about {years_effective:g}+ years "
                f"(overrides Tsenta structured min={ymin_n})"
            )
            if snippet:
                why += f" — {snippet}"
        else:
            why = f"Tsenta minimum required years is {ymin_n} (>=5)"
        return out("SKIP", "years_5+", [why])
    if title_is_staff_plus(title) or str(posting.get("seniorityLevel") or "").lower() in {"lead", "staff", "principal", "manager", "director", "architect"}:
        return out("SKIP", "staff_lead", [f"level is Staff/Principal/Lead/Manager/Director/Architect ({title})"])
    if title_is_senior(title) and years_effective is not None and years_effective >= 5:
        return out("SKIP", "years_5+", [f"Senior role with minimum {years_effective:g} years"])
    if posting.get("jobType") == "INTERNSHIP" or _INTERN_TITLE.search(title) or _INTERN_TITLE.search(str(posting.get("graduationEligibility") or "")):
        return out("SKIP", "intern_grad", ["internship, apprenticeship, or new-grad class of 2027+"])
    if _DISALLOWED_TITLE.search(title) or _HARDWARE_TITLE.search(title):
        return out("SKIP", "domain", [f"title points to a disallowed domain ({title})"])
    if pay is not None and pay < MIN_PAY_USD:
        return out("SKIP", "low_pay", [f"pay maximum is about ${pay:,.0f}/year (under $70k)"])
    if posting.get("company_segment") == "staffing_agency" or looks_like_staffing(posting):
        return out("SKIP", "staffing", ["staffing agency, C2C, or contract-to-hire repost"])
    if excl and is_staffing_twin(posting, excl):
        return out("SKIP", "staffing_twin", ["staffing twin of a role already in his Tsenta applications"])
    if _CLOSED.search(plain[:2000]):
        return out("SKIP", "closed", ["posting appears closed or expired"])
    if len(plain) < MIN_DESC_CHARS:
        return out("UNSURE", "thin_desc", ["posting text is too short or a placeholder; cannot judge fit"])
    # Structured vs text years conflict, and the text is truncated or unclear:
    # do not APPLY. The candidate should only be asked to review UNSURE rows.
    if text_y.get("truncated") and text_y.get("unclear"):
        struct_ok = ymin_n is None or ymin_n <= 4
        text_ok = text_y.get("applicable") is None or text_y["applicable"] <= 4
        if struct_ok and (text_y.get("applicable") is not None or text_y.get("unclear")):
            if text_y.get("applicable") is None or (
                ymin_n is not None and years_bucket(text_y["applicable"]) != years_bucket(ymin_n)
            ) or text_ok:
                return out(
                    "UNSURE",
                    "years_conflict",
                    ["structured and posting-text years conflict or the years language is truncated/unclear"],
                )
    return out(None, "", reasons)


def format_signals(
    posting: dict[str, Any],
    tsenta: dict[str, Any],
    h1b: dict[str, Any],
    excl: dict[str, Any] | None,
    pre: dict[str, Any],
) -> str:
    lines = ["COMPANY SIGNALS"]
    lines.append(f"Tsenta posting sponsorship field: {tsenta.get('sponsorship') if tsenta.get('sponsorship') is not None else 'absent'}")
    lines.append(f"Tsenta citizenOnly: {tsenta.get('citizen_only')}")
    lines.append(f"Tsenta clearanceRequired: {tsenta.get('clearance_required')}")
    if tsenta.get("h1b_sponsor") is not None or tsenta.get("h1b"):
        h1b_obj = tsenta.get("h1b") or {}
        extra = []
        if h1b_obj.get("lcaCount") is not None:
            extra.append(f"{h1b_obj['lcaCount']} LCAs")
        if h1b_obj.get("latestFy") is not None:
            extra.append(f"latest FY {h1b_obj['latestFy']}")
        lines.append(
            "Tsenta company.h1bSponsor (DOL LCA history, not a promise this job sponsors): "
            f"{tsenta.get('h1b_sponsor')}" + ("; " + "; ".join(extra) if extra else "")
        )
    else:
        lines.append("Tsenta company H-1B history: not present on this posting")
    if h1b.get("matched_name"):
        lines.append(
            "USCIS H-1B Employer Data Hub (FY2021-2023 initial+continuing approvals): "
            f"matched {h1b['matched_name']!r}; {h1b['approvals_recent']} approvals "
            f"(match_score {h1b['match_score']})"
        )
    else:
        lines.append("USCIS H-1B Employer Data Hub (FY2021-2023): no employer match")
    lines.append(f"Tsenta structured yearsOfExperienceMin/Max: min={posting.get('yearsOfExperienceMin')}, max={posting.get('yearsOfExperienceMax')}")
    text_y = pre.get("text_years") or {}
    if text_y.get("applicable") is not None:
        snippet = (text_y.get("snippets") or [""])[0][:180]
        lines.append(
            "Posting-text years (Master's alternatives allowed; PhD-only paths ignored): "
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
                f"Use the posting-text minimum ({text_y['applicable']:g}) because it is higher than Tsenta structured min={ymin_n}."
            )
    elif text_y.get("unclear"):
        lines.append(
            "Posting-text years are truncated or unclear. If they conflict with the structured years field, choose UNSURE rather than APPLY."
        )
    else:
        lines.append("Posting-text years: no required-years figure found in the description.")
    lines.append(f"Tsenta jobType={posting.get('jobType')}, seniorityLevel={posting.get('seniorityLevel')}, employmentType={posting.get('employmentType')}, workplaceType={posting.get('workplaceType')}")
    lines.append(f"Tsenta company_segment={posting.get('company_segment')}")
    pay = pre.get("pay")
    if pay is not None:
        lines.append(f"Listed pay maximum, annualized USD (approx): ${pay:,.0f}")
    else:
        lines.append(
            f"Listed pay: min={posting.get('salaryMin')} max={posting.get('salaryMax')} "
            f"{posting.get('salaryCurrency')} {posting.get('salaryPeriod')} (could not annualize)"
        )
    lines.append(f"Structured location classification: {pre.get('loc_class')}")
    if excl and excl.get("summaries"):
        lines.append("Roles already in his Tsenta applications (for staffing-twin checks), up to 80:")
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
) -> str:
    description = trim_chars(strip_html(str(posting.get("description") or "")), DESC_LIMIT)
    job = "\n".join([
        "JOB",
        f"Title: {str(posting.get('title') or '').strip()}",
        f"Company: {str(posting.get('company') or '').strip()}",
        f"Location: {location_of(posting)}",
        f"Tsenta structured yearsOfExperienceMin/Max: min={posting.get('yearsOfExperienceMin')}, max={posting.get('yearsOfExperienceMax')} (confirm against the posting text; if the text states a higher minimum, use the text. Extract the strictest minimum that applies to a candidate with an M.S. and no PhD.)",
        "",
        description,
    ])
    return "\n\n".join([
        "CANDIDATE RESUME",
        resume,
        job,
        format_signals(posting, tsenta, h1b, excl, pre),
    ])


def cost_usd(input_tokens: int | None) -> float | None:
    if input_tokens is None:
        return None
    return round(input_tokens * INPUT_TOKEN_USD_PER_MILLION / 1_000_000, 8)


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


def merge_verdict(
    answers: dict[str, Any] | None,
    pre: dict[str, Any],
    tsenta: dict[str, Any],
    posting: dict[str, Any],
) -> tuple[str, list[str], str, str]:
    """Return verdict, reasons, skip/unsure code, required-years label."""
    reasons: list[str] = []
    code = ""
    years = pre.get("years_label") or "not_stated"
    if years == "not_stated" and answers:
        years = str(answers.get("min_years") or "not_stated")
    elif answers and str(answers.get("min_years") or "") == "5+":
        # Jev may catch a text minimum the parser missed.
        years = "5+"
    if years == "not_stated" and posting.get("yearsOfExperienceMin") is not None:
        ymin = _to_int(posting.get("yearsOfExperienceMin"))
        years = years_bucket(ymin)

    if pre.get("verdict") == "SKIP":
        return "SKIP", list(pre.get("reasons") or ["deterministic skip"]), pre.get("code") or "precheck", years
    if pre.get("verdict") == "UNSURE":
        return "UNSURE", list(pre.get("reasons") or ["insufficient evidence"]), pre.get("code") or "unsure", years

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
    if years in _YEARS_SKIP:
        return skip("minimum required experience is 5+ years", "years_5+")
    if level == "staff_plus":
        return skip("level is Staff/Principal/Lead/Manager/Director/Architect", "staff_lead")
    if level == "senior" and years in _YEARS_SKIP:
        return skip("Senior role with a 5+ year minimum", "years_5+")
    if _noul(answers.get("phd_required")) > 0.5:
        return skip(f"PhD is required (noul={_noul(answers.get('phd_required')):.2f})", "phd")
    if tsenta.get("sponsorship_label") == "no" or tsenta.get("citizen_only") is True or tsenta.get("clearance_required") is True:
        return skip("Tsenta structured no-sponsorship / citizen / clearance", "no_sponsor")
    if _noul(answers.get("sponsorship_blocker")) > 0.5:
        return skip(f"posting blocks sponsorship or requires clearance (noul={_noul(answers.get('sponsorship_blocker')):.2f})", "no_sponsor")
    if _noul(answers.get("staffing_c2c")) > 0.5:
        return skip("staffing agency, C2C, or staffing twin", "staffing")
    if _noul(answers.get("intern_or_grad_2027")) > 0.5:
        return skip("internship or new-grad class of 2027+", "intern_grad")
    if _noul(answers.get("disallowed_domain")) > 0.5:
        return skip("disallowed domain (hardware/CAD/GPU-infra, voice, DS-only, bioinformatics, generic SWE/QA, Power Platform, or GTM)", "domain")
    if _noul(answers.get("low_pay")) > 0.5 or (pre.get("pay") is not None and pre["pay"] < MIN_PAY_USD):
        return skip("pay maximum is under $70k/year", "low_pay")
    if _noul(answers.get("closed_expired")) > 0.5:
        return skip("posting is closed or expired", "closed")
    if fit < FIT_APPLY_MIN and jev_verdict != "UNSURE":
        return skip(f"role fit is below mixed ({fit:.2f} < {FIT_APPLY_MIN})", "poor_fit")

    # UNSURE only for missing or conflicting evidence
    if level == "senior" and years == "not_stated" and posting.get("yearsOfExperienceMin") is None:
        return "UNSURE", reasons + ["Senior title but minimum years are not stated"], "unsure_years", years
    if loc == "uncertain" and pre.get("loc_class") in {None, "uncertain"}:
        return "UNSURE", reasons + ["location is ambiguous (not clearly US or clearly abroad)"], "unsure_location", years
    if jev_verdict == "UNSURE":
        return "UNSURE", reasons + ["Jev marked UNSURE (missing or conflicting evidence)"], "unsure", years
    if jev_verdict == "SKIP":
        return skip(f"Jev overall SKIP (fit {fit:.2f}; no single flag above threshold)", "jev_skip")

    reasons.append(f"fit {fit:.2f}; no hard blockers")
    if years == "not_stated":
        reasons.append(f"years not stated; judged by level={level}")
    return "APPLY", reasons, "", years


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


def call_jev(client: TypeSafeClient, state: str) -> Any:
    try:
        return client.system_one(state, QUESTIONS)
    except (TypeSafeAPIConnectionError, TypeSafeAPITimeoutError):
        time.sleep(1)
        return client.system_one(state, QUESTIONS)


def parse_response(response: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    answers = {
        "verdict": response.choices["verdict"].choice,
        "min_years": response.choices["min_years"].choice,
        "level": response.choices["level"].choice,
        "usa_location": response.choices["usa_location"].choice,
        "sponsorship_blocker": response.nouls["sponsorship_blocker"].noul,
        "phd_required": response.nouls["phd_required"].noul,
        "staffing_c2c": response.nouls["staffing_c2c"].noul,
        "intern_or_grad_2027": response.nouls["intern_or_grad_2027"].noul,
        "disallowed_domain": response.nouls["disallowed_domain"].noul,
        "low_pay": response.nouls["low_pay"].noul,
        "closed_expired": response.nouls["closed_expired"].noul,
        "defense_utility_gov": response.nouls["defense_utility_gov"].noul,
        "fit": response.scores["fit"].score,
    }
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
    usage["approx_cost_usd"] = cost_usd(usage["input_tokens"])
    return answers, confidences, usage


def append_log(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def evaluate_posting(
    client: TypeSafeClient | None,
    posting: dict[str, Any],
    resume: str,
    h1b_dir: Path,
    log_path: Path,
    excl: dict[str, Any] | None,
    call_model: bool,
) -> dict[str, Any]:
    company = str(posting.get("company") or "").strip()
    title = str(posting.get("title") or "").strip()
    tsenta = tsenta_signals(posting)
    h1b = lookup_employer(company, data_dir=h1b_dir)
    pre = precheck(posting, tsenta, excl)
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    answers = None
    confidences: dict[str, Any] = {}
    usage: dict[str, Any] = {}
    model = None

    if pre.get('verdict') in {'SKIP', 'UNSURE'}:
        call_model = False
    if call_model and client is not None:
        state = build_state(resume, posting, tsenta, h1b, excl, pre)
        try:
            response = call_jev(client, state)
            answers, confidences, usage = parse_response(response)
            model = getattr(response, "model", None)
        except TypeSafeAPIError as exc:
            kind = "out_of_credits" if exc.status == 402 else "api_error"
            reasons = (
                ["TypeSafe API returned 402: out of credits. Add credits and retry."]
                if kind == "out_of_credits"
                else [f"TypeSafe API error {exc.status}: {exc}"]
            )
            # Still apply a decisive structured skip if we have one.
            if pre.get("verdict") == "SKIP":
                answers = None
            else:
                err = {
                    "id": posting.get("id"),
                    "url": posting.get("url"),
                    "company": company,
                    "title": title,
                    "location": location_of(posting),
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
                    "location": location_of(posting),
                    "verdict": "UNSURE",
                    "decision": "UNSURE",
                    "reasons": [f"network error after one retry: {exc}"],
                    "skip_reason": "error",
                    "error": "network_error",
                    "timestamp": now,
                }
                append_log(log_path, err)
                return err

    verdict, reasons, skip_reason, years = merge_verdict(answers, pre, tsenta, posting)
    fit = round(float(answers["fit"]), 4) if answers and answers.get("fit") is not None else None
    defense = _noul(answers.get("defense_utility_gov")) if answers else 0.0
    rank_score = 0.0
    if verdict == "APPLY" and fit is not None:
        rank_score = fit
        if tsenta.get("sponsorship_label") == "yes" or tsenta.get("h1b_sponsor") or _to_int((h1b or {}).get("approvals_recent")) > 0:
            rank_score += PRIORITY_FIT_BOOST
        if defense > 0.5:
            rank_score -= DEFENSE_PENALTY
    record = {
        "id": posting.get("id"),
        "url": posting.get("url"),
        "company": company,
        "title": title,
        "location": location_of(posting),
        "verdict": verdict,
        "decision": verdict,  # backward compatible
        "reasons": reasons,
        "skip_reason": skip_reason,
        "min_years": years,
        "level": answers.get("level") if answers else None,
        "usa_location": answers.get("usa_location") if answers else pre.get("loc_class"),
        "fit": fit,
        "rank_score": round(rank_score, 4),
        "sponsor": sponsor_label(tsenta, h1b, reasons),
        "defense_utility_gov": round(defense, 4) if answers else None,
        "confidences": {k: round(float(v), 4) for k, v in confidences.items()} if confidences else {},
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
    append_log(log_path, record)
    if usage.get("error") == "out_of_credits" or (isinstance(usage, dict) and False):
        pass
    return record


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


def summarize(records: list[dict[str, Any]], pre_skip: dict[str, int]) -> dict[str, Any]:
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
        "skip": sum(1 for x in records if (x.get("verdict") or x.get("decision")) == "SKIP") + pre_skip.get("already_applied", 0) + pre_skip.get("no_description", 0),
        "scored": sum(1 for x in records if (x.get("usage") or {}).get("input_tokens")),
        "error": sum(1 for x in records if x.get("error")),
        "skip_counts": skip_counts,
        "input_tokens": input_tokens if known else None,
        "output_tokens": output_tokens if known else None,
        "approx_cost_usd": cost_usd(input_tokens) if known else None,
        "pricing": {
            "input_usd_per_million_tokens": INPUT_TOKEN_USD_PER_MILLION,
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


def print_table(ranked: list[dict[str, Any]], totals: dict[str, Any], top: int, considered: int) -> None:
    applies = [r for r in ranked if r.get("verdict") == "APPLY"]
    unsures = [r for r in ranked if r.get("verdict") == "UNSURE"]
    shown = applies[:top]
    lines = [
        f"job_gate  APPLY {len(applies)} (showing top {len(shown)})  "
        f"UNSURE {len(unsures)}  SKIP {totals.get('skip', 0)}  "
        f"(considered {considered}; Jev scored {totals.get('scored', 0)})"
    ]
    header = (
        f"{'Vd':<7} {'Fit':<5} {'Yrs':<5} {'Location':<18} "
        f"{'Company':<20} {'Role':<28} {'Sponsor':<11} Reason"
    )
    lines.append(header)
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
    if tokens is not None:
        scored = totals.get("scored") or 0
        per = f"; ~{tokens // scored} tokens/call, ${((cost or 0) / scored):.6f}/call" if scored else ""
        lines.append(
            f"Jev: {scored} scored, {tokens} input tokens, ${cost:.6f} total "
            f"(${INPUT_TOKEN_USD_PER_MILLION}/M input, output free){per}"
        )
    text = "\n".join(lines)
    if text.count("\n") + 1 > 60:
        compact = [ln for ln in lines if not ln.startswith("        ")]
        text = "\n".join(compact)
    print(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rank job postings with TypeSafe Jev.")
    parser.add_argument("input", nargs="*", help="Tsenta write_to_file dump(s) or a JSON list of postings.")
    parser.add_argument("--exclude", nargs="*", default=[], help="Tsenta list-applications dump(s) to skip.")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="APPLY rows to print (default 10).")
    parser.add_argument("--resume", default=str(DEFAULT_RESUME), help="Plain-text résumé path.")
    parser.add_argument("--h1b-dir", default=str(DEFAULT_H1B_DIR), help="USCIS H-1B CSV directory.")
    parser.add_argument("--log", default=str(DEFAULT_LOG), help="JSONL decision log path.")
    parser.add_argument("--print-ids", action="store_true", help="Print job ids from the input and exit (no Jev calls).")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print the full ranked JSON instead of the table.")
    parser.add_argument("--jsonl", action="store_true", help="Print one ranked JSON object per line.")
    args = parser.parse_args(argv)

    jobs = load_postings(args.input)
    if args.print_ids:
        return print_ids(jobs)
    if not jobs:
        print("No postings found in input.", file=sys.stderr)
        return 1

    exclude_keys, excl_meta = load_exclusions(args.exclude)
    pre_skip: dict[str, int] = {}
    to_score: list[dict[str, Any]] = []
    already_records: list[dict[str, Any]] = []
    for job in jobs:
        if is_excluded(job, exclude_keys):
            pre_skip["already_applied"] = pre_skip.get("already_applied", 0) + 1
            continue
        if not (job.get("description") or "").strip():
            pre_skip["no_description"] = pre_skip.get("no_description", 0) + 1
            continue
        to_score.append(job)

    if not to_score and not already_records:
        totals = summarize([], pre_skip)
        print_table([], totals, args.top, considered=len(jobs))
        print(
            "Nothing to score. If no_description is set, pass get-jobs-by-ids output "
            "(use --print-ids on the recommendations file first).",
            file=sys.stderr,
        )
        return 1

    if not os.environ.get("TYPESAFE_API_KEY"):
        print("TYPESAFE_API_KEY is not set.", file=sys.stderr)
        return 2

    resume = load_resume(Path(args.resume))
    records: list[dict[str, Any]] = []
    log_path = Path(args.log)
    with TypeSafeClient(model="jev-latest", retry=RetryPolicy(max_retries=1)) as client:
        for posting in to_score:
            record = evaluate_posting(
                client,
                posting,
                resume,
                Path(args.h1b_dir),
                log_path,
                excl_meta,
                call_model=True,
            )
            records.append(record)
            if record.get("error") == "out_of_credits":
                break

    ranked = rank_records(records)
    totals = summarize(ranked, pre_skip)
    if args.jsonl:
        for item in ranked:
            print(json.dumps(item, ensure_ascii=False))
        print(json.dumps({"totals": totals, "considered": len(jobs)}, ensure_ascii=False))
    elif args.as_json:
        print(json.dumps({"ranked": ranked, "totals": totals, "considered": len(jobs)}, ensure_ascii=False, indent=2))
    else:
        print_table(ranked, totals, args.top, considered=len(jobs))
    return 0 if totals.get("error", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
