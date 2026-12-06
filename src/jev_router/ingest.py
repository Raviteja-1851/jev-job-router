"""Load postings, exclusion lists, and a local résumé file.

Résumé text is read from a path the caller supplies. Lines that look like a
phone, street address, or national-id label are dropped before the text is
trimmed. The résumé file is never part of this package.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from jev_router.textutil import norm_name, trim_words

_WRAPPER = re.compile(r"</?cursor_untrusted_data(?:_redacted)?[^>]*>", re.I)
_FULL_TEXT = re.compile(r"Full text:\s+(/[^\s]+?\.txt)")


def load_resume(path: Path, word_limit: int = 2500) -> str:
    if not path.is_file():
        raise SystemExit(f"Resume file not found: {path}")
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    drop = re.compile(
        r"(?i)^(ssn|social security|date of birth|dob|phone|tel|email|e-mail|address|street|zip|zip code)\s*:"
    )
    kept = [line for line in text.splitlines() if not drop.match(line.strip())]
    return trim_words("\n".join(kept).strip(), word_limit)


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
    if (
        isinstance(company, str)
        and company
        and "·" not in company
        and not company.lower().startswith("hq in")
    ):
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
            "h1b_sponsor": raw.get(
                "h1b_sponsor", raw.get("h1bSponsor", (company or {}).get("h1bSponsor"))
            ),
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
        "company_line": (job.get("company") or {}).get("line")
        if isinstance(job.get("company"), dict)
        else None,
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
        return merge_jobs(
            [j for obj in _json_objects(sys.stdin.read()) for j in jobs_from_obj(obj)]
        )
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
            if existing.get("tsenta_sponsorship") and not (
                merged.get("tsenta_sponsorship") or {}
            ).get("h1b"):
                merged["tsenta_sponsorship"] = {
                    **(existing.get("tsenta_sponsorship") or {}),
                    **(merged.get("tsenta_sponsorship") or {}),
                }
            by_key[key] = merged
        else:
            for field in (
                "company_segment",
                "salaryMax",
                "salaryMin",
                "salaryCurrency",
                "salaryPeriod",
                "yearsOfExperienceMin",
                "jobType",
                "seniorityLevel",
            ):
                if existing.get(field) in (
                    None,
                    "",
                    [],
                ) and job.get(field) not in (
                    None,
                    "",
                    [],
                ):
                    existing[field] = job[field]
            if (job.get("tsenta_sponsorship") or {}).get("h1b") and not (
                existing.get("tsenta_sponsorship") or {}
            ).get("h1b"):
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
        return urlunparse(
            (parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", "", "")
        )
    except Exception:
        return url.strip().lower().rstrip("/")


def applications_from_obj(obj: Any) -> list[dict[str, Any]]:
    obj = _unwrap_result(obj)
    if isinstance(obj, dict) and "applications" in obj:
        return [a for a in obj["applications"] if isinstance(a, dict)]
    if isinstance(obj, list):
        rows = []
        for item in obj:
            if isinstance(item, dict) and "applications" in item:
                rows.extend(applications_from_obj(item))
            elif isinstance(item, dict) and (
                item.get("listingId") or item.get("jobTitle") or item.get("applicationId")
            ):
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
                company = norm_name(app.get("companyName") or app.get("company"))
                title = norm_name(app.get("jobTitle") or app.get("title"))
                loc = norm_name(
                    ", ".join(app.get("locations") or [])
                    if isinstance(app.get("locations"), list)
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
                    summaries.append(
                        f"{app.get('companyName') or company} — {app.get('jobTitle') or title}"
                    )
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
    company = norm_name(job.get("company"))
    title = norm_name(job.get("title"))
    return bool(company and title and f"ct:{company}|{title}" in keys)


def print_ids(jobs: list[dict[str, Any]]) -> int:
    ids = [j["id"] for j in jobs if j.get("id")]
    print(
        json.dumps(
            {
                "count": len(jobs),
                "with_id": len(ids),
                "with_description": sum(1 for j in jobs if (j.get("description") or "").strip()),
                "ids": ids,
            },
            ensure_ascii=False,
        )
    )
    return 0 if ids else 1
