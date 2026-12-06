"""Regression tests for posting-text years extraction."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from job_gate import parse_text_years, years_bucket


CASES = [
    (
        "Meta 8+ or 4+ with PhD",
        "Qualifications:\n8+ years of programming experience in a relevant language OR 4+ years experience with a PhD Bachelor's degree in Computer Science",
        8,
    ),
    (
        "Master's alternative allowed",
        "8+ years of software experience, or 4+ years with a Master's degree.",
        4,
    ),
    (
        "MS mid path, PhD ignored",
        "8+ years of experience, or 6+ years with a Master's, or 4+ years with a PhD.",
        6,
    ),
    (
        "AbbVie degree list with curly apostrophes",
        "Bachelor’s degree with 9 years’ experience, Master’s degree with 8 years’ experience, or PhD with 4 years’ in Computer Science",
        8,
    ),
    ("plain 5+", "Minimum qualifications: 5+ years of experience in software engineering.", 5),
    ("4+ is OK", "We require at least 4 years of professional experience in AI/ML.", 4),
    ("preferred ignored", "Required: 3+ years of experience in Python. Preferred: 5+ years of experience in ML.", 3),
    ("CrowdStrike moat is not a requirement", "using CrowdStrikes 15 year data moat. On the SafeMind Platform.", None),
    (
        "fixed term then a real minimum",
        "This is a 1-year fixed term appointment, renewable based on available funding. 2+ years of experience in systems programming is required.",
        2,
    ),
    (
        "company history then a real minimum",
        "scientific rigor for over 20 years. We consistently provide fellow scientists 3+ years of experience in AI is required.",
        3,
    ),
]


def test_cases():
    failed = []
    for name, text, expected in CASES:
        got = parse_text_years(text)["applicable"]
        if got != expected and not (got is None and expected is None):
            failed.append((name, got, expected))
    assert not failed, failed
    assert years_bucket(4) == "3-4"
    assert years_bucket(5) == "5+"
    assert years_bucket(8) == "5+"


if __name__ == "__main__":
    test_cases()
    print("ok", len(CASES))
