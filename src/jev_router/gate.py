"""Deterministic job-posting gates.

Location parsing, required-years extraction, staffing and duplicate detection,
pay floor, sponsorship blockers, and seniority checks run before any model
call. Nothing here reads the network or an API key.
"""

from __future__ import annotations

import re
from typing import Any

from jev_router.config import DEFAULT_CONFIG, Config
from jev_router.textutil import norm_name as _norm_name
from jev_router.textutil import strip_html

_YES = frozenset(
    {
        "yes",
        "true",
        "available",
        "sponsors",
        "sponsor",
        "will_sponsor",
        "willsponsor",
        "offered",
        "provided",
        "offered_sponsorship",
    }
)
_NO = frozenset(
    {
        "no",
        "false",
        "not_available",
        "notavailable",
        "not_offered",
        "notoffered",
        "unavailable",
        "does_not_sponsor",
        "doesnotsponsor",
        "no_sponsorship",
        "nosponsorship",
        "not_sponsored",
        "notsponsored",
    }
)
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
_CLOSED = re.compile(
    r"\b(no longer accepting|job (has )?expir(?:ed|ed)|posting is closed|this requisition is closed)\b",
    re.I,
)

_US_STATE_ABBR = {
    "al",
    "ak",
    "az",
    "ar",
    "ca",
    "co",
    "ct",
    "de",
    "fl",
    "ga",
    "hi",
    "id",
    "il",
    "in",
    "ia",
    "ks",
    "ky",
    "la",
    "me",
    "md",
    "ma",
    "mi",
    "mn",
    "ms",
    "mo",
    "mt",
    "ne",
    "nv",
    "nh",
    "nj",
    "nm",
    "ny",
    "nc",
    "nd",
    "oh",
    "ok",
    "or",
    "pa",
    "ri",
    "sc",
    "sd",
    "tn",
    "tx",
    "ut",
    "vt",
    "va",
    "wa",
    "wv",
    "wi",
    "wy",
    "dc",
}
_US_STATES = {
    "alabama",
    "alaska",
    "arizona",
    "arkansas",
    "california",
    "colorado",
    "connecticut",
    "delaware",
    "florida",
    "georgia",
    "hawaii",
    "idaho",
    "illinois",
    "indiana",
    "iowa",
    "kansas",
    "kentucky",
    "louisiana",
    "maine",
    "maryland",
    "massachusetts",
    "michigan",
    "minnesota",
    "mississippi",
    "missouri",
    "montana",
    "nebraska",
    "nevada",
    "new hampshire",
    "new jersey",
    "new mexico",
    "new york",
    "north carolina",
    "north dakota",
    "ohio",
    "oklahoma",
    "oregon",
    "pennsylvania",
    "rhode island",
    "south carolina",
    "south dakota",
    "tennessee",
    "texas",
    "utah",
    "vermont",
    "virginia",
    "washington",
    "west virginia",
    "wisconsin",
    "wyoming",
    "district of columbia",
    "puerto rico",
}
_US_CITIES = {
    "new york",
    "new york city",
    "nyc",
    "brooklyn",
    "manhattan",
    "san francisco",
    "sf",
    "bay area",
    "los angeles",
    "seattle",
    "chicago",
    "austin",
    "dallas",
    "houston",
    "atlanta",
    "boston",
    "denver",
    "miami",
    "philadelphia",
    "phoenix",
    "san jose",
    "san diego",
    "santa clara",
    "sunnyvale",
    "mountain view",
    "palo alto",
    "redwood city",
    "menlo park",
    "irvine",
    "seattle",
    "bellevue",
    "redmond",
    "portland",
    "minneapolis",
    "detroit",
    "charlotte",
    "raleigh",
    "nashville",
    "memphis",
    "orlando",
    "tampa",
    "pittsburgh",
    "baltimore",
    "washington",
    "arlington",
    "mclean",
    "reston",
    "herndon",
    "horsham",
    "naperville",
    "waltham",
    "santa monica",
    "chillicothe",
    "whitestown",
    "wadsworth",
    "north chicago",
    "texas city",
    "mesa",
    "louisville",
}
_FOREIGN_MARKERS = {
    "india",
    "indian",
    "hyderabad",
    "bengaluru",
    "bangalore",
    "chennai",
    "mumbai",
    "pune",
    "noida",
    "gurgaon",
    "gurugram",
    "delhi",
    "ind",
    "canada",
    "canadian",
    "toronto",
    "vancouver",
    "montreal",
    "ottawa",
    "germany",
    "german",
    "berlin",
    "munich",
    "münchen",
    "frankfurt",
    "hamburg",
    "united kingdom",
    "uk",
    "england",
    "scotland",
    "wales",
    "london",
    "gb",
    "denmark",
    "copenhagen",
    "finland",
    "helsinki",
    "sweden",
    "stockholm",
    "norway",
    "oslo",
    "netherlands",
    "amsterdam",
    "france",
    "paris",
    "ireland",
    "dublin",
    "spain",
    "madrid",
    "italy",
    "rome",
    "milan",
    "switzerland",
    "zurich",
    "australia",
    "sydney",
    "melbourne",
    "singapore",
    "japan",
    "tokyo",
    "korea",
    "seoul",
    "china",
    "shanghai",
    "beijing",
    "brazil",
    "colombia",
    "medellin",
    "mexico",
    "poland",
    "warsaw",
    "israel",
    "tel aviv",
    "uae",
    "dubai",
    "estonia",
    "portugal",
    "lisbon",
    "austria",
    "belgium",
    "czech",
    "romania",
    "philippines",
    "vietnam",
    "taiwan",
    "hong kong",
}
_FOREIGN_CODES = {
    "in",
    "ind",
    "de",
    "ger",
    "ca",
    "can",
    "gb",
    "uk",
    "dk",
    "fi",
    "se",
    "no",
    "nl",
    "fr",
    "ie",
    "es",
    "it",
    "ch",
    "au",
    "sg",
    "jp",
    "kr",
    "cn",
    "br",
    "co",
    "mx",
    "pl",
    "il",
    "ae",
    "pt",
    "at",
    "be",
    "cz",
    "ro",
    "ph",
    "vn",
    "tw",
    "hk",
}
# "CA" is California in US addresses; only treat as Canada when paired with Canada words or as a country token "Canada, CA" is messy. Don't use CA as foreign code alone.
_FOREIGN_CODES.discard("ca")
_FOREIGN_CODES.discard("in")  # Indiana vs India; require "india" or "ind" or city
_FX_TO_USD = {
    "USD": 1.0,
    "CAD": 0.73,
    "GBP": 1.27,
    "EUR": 1.08,
    "AUD": 0.65,
    "INR": 0.012,
}

_COMMON_TITLES = {
    "machine learning engineer",
    "ai engineer",
    "software engineer",
    "data engineer",
    "data scientist",
    "software developer",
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
    # Staffing firm posting a title already present in the exclusion list.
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
        for x in (
            job.get("company"),
            job.get("company_line"),
            job.get("title"),
            job.get("description", "")[:1500],
        )
    )
    return bool(_STAFFING_TEXT.search(blob))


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
    return bool(
        re.search(r",\s*([a-z]{2})\b", low)
        and re.search(r",\s*(" + "|".join(_US_STATE_ABBR) + r")\b", low)
        and not _has_foreign_marker(low)
    )


def classify_one_location(text: str) -> str:
    low = re.sub(r"[./;|]+", ",", (text or "").lower())
    low = re.sub(r"\s+", " ", low).strip()
    if not low:
        return "uncertain"
    if re.search(
        r"\b(remote[ -]?usa|usa[ -]?remote|remote[ -]?us\b|us[ -]?remote|remote[ -]united states|united states[ -]remote)\b",
        low,
    ):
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
        return (
            "remote_us"
            if remote
            and not any(re.search(rf"\b{re.escape(s)}\b", low) for s in _US_STATES)
            and not re.search(r",\s*(" + "|".join(_US_STATE_ABBR) + r")\b", low)
            else "usa"
        )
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
    if any(x == "outside_us" for x in labels) and not any(
        x in {"usa", "remote_us"} for x in labels
    ):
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
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fifteen": 15,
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


def years_bucket(n: float | int | None, skip_at: float = 5) -> str:
    """Bucket a minimum-years figure. The default buckets match a ceiling of 4."""
    if n is None:
        return "not_stated"
    value = float(n)
    if value >= skip_at:
        if float(skip_at).is_integer():
            return f"{int(skip_at)}+"
        return f"{skip_at:g}+"
    if value <= 2:
        return "0-2"
    if skip_at == 5:
        return "3-4"
    upper = int(skip_at) - 1 if float(skip_at).is_integer() else skip_at
    return f"3-{upper}"


def years_skip_labels(skip_at: float = 5) -> frozenset[str]:
    """Labels from the model that mean the posting asks for too many years."""
    if skip_at == 5:
        return _YEARS_SKIP
    label = years_bucket(skip_at, skip_at)
    labels = {label}
    if float(skip_at).is_integer():
        labels.add(str(int(skip_at)))
    return frozenset(labels)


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


def _candidate_can_use(path_degree: str | None, candidate_degree: str = "masters") -> bool:
    """Whether a degree-specific years path applies to this candidate."""
    if path_degree is None:
        return True
    if candidate_degree == "phd":
        return path_degree in {"bachelors", "masters", "phd"}
    if candidate_degree == "bachelors":
        return path_degree == "bachelors"
    return path_degree in {"bachelors", "masters"}


def _looks_preferred(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 90) : start]
    if _PREFERRED_NEAR.search(window):
        return True
    # "Preferred Qualifications" header before this mention, without a later
    # "Minimum/Basic/Required Qualifications" in between.
    header = text[max(0, start - 600) : start]
    pref = list(
        re.finditer(
            r"preferred\s+qualifications|nice(?:\s+to|\s+[-])?\s*have(?:\s+qualifications)?",
            header,
            re.I,
        )
    )
    req = list(
        re.finditer(
            r"(?:minimum|basic|required|must[- ]have)\s+qualifications",
            header,
            re.I,
        )
    )
    if pref and (not req or pref[-1].start() > req[-1].start()):
        return True
    return False


def _looks_noise(text: str, start: int, end: int) -> bool:
    # Only this mention — a wide window would also kill a later real
    # requirement after "for over 20 years" of company history.
    prefix = text[max(0, start - 24) : start]
    suffix = text[end : min(len(text), end + 24)]
    span = text[start : min(len(text), end + 24)]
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
    window = text[max(0, start - 40) : min(len(text), end + 80)]
    return bool(_EXPERIENCE_NEAR.search(window))


def _degree_for_span(text: str, start: int, end: int) -> str | None:
    # Prefer a tight "with a PhD/Master's" attached to this mention.
    # Do not look across an "or" — that belongs to a sibling alternative.
    after = text[end : min(len(text), end + 80)]
    cut = re.search(r"\bor\b", after, re.I)
    if cut:
        after = after[: cut.start()]
    m = _WITH_DEGREE.search(after)
    if m:
        return _degree_kind(m.group("deg"))
    before = text[max(0, start - 80) : start]
    cut = re.search(r"\bor\b", before, re.I)
    if cut:
        before = before[cut.end() :]
    m = _WITH_DEGREE.search(before)
    if m:
        return _degree_kind(m.group("deg"))
    pre = text[max(0, start - 100) : end + 5]
    for m2 in _DEGREE_THEN_YEARS.finditer(pre):
        abs_n1 = max(0, start - 100) + m2.start("n1")
        if abs(abs_n1 - start) <= 20:
            return _degree_kind(m2.group("deg"))
    return None


def parse_text_years(
    plain: str,
    raw: str | None = None,
    degree: str = "masters",
    skip_at: float = 5,
) -> dict[str, Any]:
    """Extract the minimum years that apply to this candidate from posting text.

    ``degree`` chooses which alternatives count. A master's candidate may use a
    master's path and may not use a PhD-only path. Preferred and company-history
    figures are ignored.
    """
    text = (plain or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    raw_n = (
        (raw or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        if raw
        else raw
    )
    truncated = description_truncated(text, raw_n if raw else raw)
    mentions: list[dict[str, Any]] = []

    for match in _YEARS_MENTION.finditer(text):
        n1 = _to_year_num(match.group("n1"))
        if n1 is None or n1 > 20 or n1 < 1:
            continue
        # "15 year data moat" / "20 year history" — singular "year" counts only
        # when it is "year of experience" (not marketing copy).
        if re.search(r"\byear\b", match.group(0), re.I) and not re.search(
            r"\byears\b|\byrs\b", match.group(0), re.I
        ):
            after = text[match.end() : min(len(text), match.end() + 40)]
            if not re.search(
                r"^\s*(?:of\s+)?(?:relevant\s+|professional\s+|work\s+)?experience", after, re.I
            ):
                continue
        if _looks_noise(text, match.start(), match.end()):
            continue
        if not _has_experience_context(text, match.start(), match.end()):
            # "minimum of 4 years" still counts even without the word experience.
            # "or 4+ years with a PhD" often omits "experience".
            lead = text[max(0, match.start() - 30) : match.start()]
            after = text[match.end() : min(len(text), match.end() + 50)]
            if not (
                re.search(r"at\s+least|minimum|min(?:imum)?\.?|no\s+less\s+than", lead, re.I)
                or re.search(r"\bwith\s+(?:a |an )?(?:ph\.?d|doctorate|master)", after, re.I)
                or re.search(r"\bor\b", lead, re.I)
            ):
                continue
        if _looks_preferred(text, match.start(), match.end()):
            continue
        mentions.append(
            {
                "years": n1,  # range lower bound
                "n2": _to_year_num(match.group("n2")),
                "start": match.start(),
                "end": match.end(),
                "degree": _degree_for_span(text, match.start(), match.end()),
                "snippet": text[max(0, match.start() - 20) : min(len(text), match.end() + 60)]
                .replace("\n", " ")
                .strip(),
            }
        )

    # Degree-then-years forms not already captured
    for match in _DEGREE_THEN_YEARS.finditer(text):
        n1 = _to_year_num(match.group("n1"))
        if n1 is None or n1 > 20:
            continue
        if _looks_preferred(text, match.start(), match.end()) or _looks_noise(
            text, match.start(), match.end()
        ):
            continue
        already = any(abs(m["start"] - match.start("n1")) < 5 for m in mentions)
        if already:
            continue
        mentions.append(
            {
                "years": n1,
                "n2": None,
                "start": match.start(),
                "end": match.end(),
                "degree": _degree_kind(match.group("deg")),
                "snippet": match.group().replace("\n", " ").strip(),
            }
        )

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
        usable = [x for x in group if _candidate_can_use(x["degree"], degree)]
        paths.extend({"years": x["years"], "degree": x["degree"]} for x in group)
        snippets.append(" | ".join(x["snippet"] for x in group)[:240])
        if not usable:
            # Only a PhD path was listed in this alternative group.
            continue
        best = min(x["years"] for x in usable)
        # Among independent (non-OR) requirements, the stricter (higher) floor wins.
        # Inside an OR group we already took the best path the candidate can use.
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
            tail,
            re.I,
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
        "bucket": (
            years_bucket(applicable, skip_at)
            if applicable is not None
            else ("unclear" if unclear else "not_stated")
        ),
        "snippets": snippets,
        "unclear": unclear,
        "truncated": truncated,
        "paths": paths,
    }


def employer_excluded(company: str, names: tuple[str, ...]) -> str | None:
    """Return the configured name that matches ``company`` as a whole word."""
    for name in names:
        token = name.strip()
        if token and re.search(rf"\b{re.escape(token)}\b", company or "", re.I):
            return token
    return None


def _money_short(amount: float) -> str:
    if amount >= 1000 and amount % 1000 == 0:
        return f"${amount / 1000:.0f}k"
    return f"${amount:,.0f}"


def intern_title_re(start_year: int) -> re.Pattern[str]:
    """Internship / future-grad title pattern. 2027 keeps the original expression."""
    if start_year == 2027:
        return _INTERN_TITLE
    years = "|".join(str(year) for year in range(start_year, start_year + 15))
    return re.compile(
        rf"\b(intern|internship|apprentice|apprenticeship)\b|"
        rf"new college grad (?:{years})|"
        rf"class of (?:{years})|"
        rf"graduat(?:e|ing) (?:{years})|"
        rf"summer (?:{years}) intern",
        re.I,
    )


def precheck(
    posting: dict[str, Any],
    tsenta: dict[str, Any],
    excl: dict[str, Any] | None,
    config: Config | None = None,
) -> dict[str, Any]:
    """Cheap structured-field and posting-text skips. Returns verdict SKIP/UNSURE or None."""
    cfg = config or DEFAULT_CONFIG
    reasons: list[str] = []
    title = posting.get("title") or ""
    company = posting.get("company") or ""
    loc_class = classify_location_strings(
        posting.get("locations") or [posting.get("location") or ""]
    )
    ymin = posting.get("yearsOfExperienceMin")
    try:
        ymin_n = int(ymin) if ymin is not None else None
    except (TypeError, ValueError):
        ymin_n = None
    pay = annual_pay_max_usd(posting)
    desc = posting.get("description") or ""
    plain = strip_html(desc).strip()
    text_y = parse_text_years(plain, desc, degree=cfg.degree, skip_at=cfg.years_skip_at)
    # Text overrides structured years only when it is higher.
    years_effective = ymin_n
    years_source = "structured" if ymin_n is not None else None
    if text_y.get("applicable") is not None:
        if years_effective is None or text_y["applicable"] > years_effective:
            years_effective = text_y["applicable"]
            years_source = "posting text"
    skip_at = cfg.years_skip_at
    years_label = (
        years_bucket(years_effective, skip_at) if years_effective is not None else "not_stated"
    )
    ceiling = cfg.max_acceptable_minimum

    def out(verdict: str | None, code: str = "", why: list[str] | None = None) -> dict[str, Any]:
        label = years_label
        if verdict == "SKIP" and code == "years_5+":
            label = (
                years_bucket(years_effective, skip_at)
                if years_effective is not None
                else years_bucket(skip_at, skip_at)
            )
        return {
            "verdict": verdict,
            "code": code,
            "reasons": list(why or reasons),
            "loc_class": loc_class,
            "pay": pay,
            "text_years": text_y,
            "years_effective": years_effective,
            "years_label": label,
            "years_source": years_source,
        }

    excluded = employer_excluded(company, cfg.excluded_companies)
    if excluded:
        return out("SKIP", "excluded_company", [f"employer matches excluded company {excluded}"])
    if loc_class == "outside_us":
        return out(
            "SKIP",
            "location",
            [f"location is outside the USA ({location_of(posting) or 'see locations'})"],
        )
    if cfg.needs_sponsorship and (
        tsenta.get("citizen_only") is True
        or tsenta.get("clearance_required") is True
        or tsenta.get("sponsorship_label") == "no"
    ):
        parts = []
        if tsenta.get("sponsorship_label") == "no":
            parts.append(f"sponsorship={tsenta.get('sponsorship')}")
        if tsenta.get("citizen_only") is True:
            parts.append("citizenOnly=true")
        if tsenta.get("clearance_required") is True:
            parts.append("clearanceRequired=true")
        return out(
            "SKIP",
            "no_sponsor",
            ["explicit no-sponsorship / citizen / clearance: " + "; ".join(parts)],
        )
    if years_effective is not None and years_effective >= skip_at:
        snippet = (text_y.get("snippets") or [""])[0][:160]
        if years_source == "posting text":
            why = (
                f"posting text requires about {years_effective:g}+ years "
                f"(overrides structured min={ymin_n})"
            )
            if snippet:
                why += f" — {snippet}"
        else:
            why = f"structured minimum required years is {ymin_n} (>={skip_at:g})"
        return out("SKIP", "years_5+", [why])
    if title_is_staff_plus(title) or str(posting.get("seniorityLevel") or "").lower() in {
        "lead",
        "staff",
        "principal",
        "manager",
        "director",
        "architect",
    }:
        return out(
            "SKIP",
            "staff_lead",
            [f"level is Staff/Principal/Lead/Manager/Director/Architect ({title})"],
        )
    if title_is_senior(title) and years_effective is not None and years_effective >= skip_at:
        return out("SKIP", "years_5+", [f"Senior role with minimum {years_effective:g} years"])
    intern_re = intern_title_re(cfg.intern_grad_year)
    if (
        posting.get("jobType") == "INTERNSHIP"
        or intern_re.search(title)
        or intern_re.search(str(posting.get("graduationEligibility") or ""))
    ):
        return out(
            "SKIP",
            "intern_grad",
            [f"internship, apprenticeship, or new-grad class of {cfg.intern_grad_year}+"],
        )
    if _DISALLOWED_TITLE.search(title) or _HARDWARE_TITLE.search(title):
        return out("SKIP", "domain", [f"title points to a disallowed domain ({title})"])
    if pay is not None and pay < cfg.min_pay_usd:
        return out(
            "SKIP",
            "low_pay",
            [f"pay maximum is about ${pay:,.0f}/year (under {_money_short(cfg.min_pay_usd)})"],
        )
    if posting.get("company_segment") == "staffing_agency" or looks_like_staffing(posting):
        return out("SKIP", "staffing", ["staffing agency, C2C, or contract-to-hire repost"])
    if excl and is_staffing_twin(posting, excl):
        return out(
            "SKIP", "staffing_twin", ["staffing twin of a role already in the exclusion list"]
        )
    if _CLOSED.search(plain[:2000]):
        return out("SKIP", "closed", ["posting appears closed or expired"])
    if len(plain) < cfg.min_description_chars:
        return out(
            "UNSURE", "thin_desc", ["posting text is too short or a placeholder; cannot judge fit"]
        )
    # Structured vs text years conflict, and the text is truncated or unclear:
    # do not APPLY. Only UNSURE rows should be escalated for review.
    if text_y.get("truncated") and text_y.get("unclear"):
        struct_ok = ymin_n is None or ymin_n <= ceiling
        text_ok = text_y.get("applicable") is None or text_y["applicable"] <= ceiling
        if struct_ok and (text_y.get("applicable") is not None or text_y.get("unclear")):
            if (
                text_y.get("applicable") is None
                or (
                    ymin_n is not None
                    and years_bucket(text_y["applicable"], skip_at) != years_bucket(ymin_n, skip_at)
                )
                or text_ok
            ):
                return out(
                    "UNSURE",
                    "years_conflict",
                    [
                        "structured and posting-text years conflict or the years language is truncated/unclear"
                    ],
                )
    return out(None, "", reasons)
