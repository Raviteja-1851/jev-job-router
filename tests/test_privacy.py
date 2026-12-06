"""The public tree must not carry secrets, résumés, or seeker identifiers."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTENT_ROOTS = ("src", "scripts", "examples")
CONTENT_FILES = (
    "README.md",
    "FETCH.txt",
    "config.example.yaml",
    ".env.example",
    "pyproject.toml",
    "LICENSE",
)
BANNED = (
    "stem opt",
    "4 years 6 months",
    "information systems",
    "dec 2025",
    "/home/box",
    "wipro",
    "@gmail",
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Allow the example address used to prove the résumé scrubber, and nothing else.
EMAIL_ALLOW = {"person@example.com"}


def _content_files():
    for name in CONTENT_FILES:
        path = ROOT / name
        if path.is_file():
            yield path
    for folder in CONTENT_ROOTS:
        base = ROOT / folder
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.is_file() and ".git" not in path.parts:
                yield path


def test_no_secret_or_resume_filenames():
    for path in ROOT.rglob("*"):
        if not path.is_file() or ".git" in path.parts or ".venv" in path.parts:
            continue
        name = path.name.lower()
        assert name != ".env"
        assert name != "resume.txt"
        assert not name.endswith(".csv")
        assert "decisions" not in name


def test_public_sources_have_no_personal_details():
    for path in _content_files():
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        for phrase in BANNED:
            assert phrase not in text, f"{phrase} found in {path}"
        for match in EMAIL.findall(path.read_text(encoding="utf-8", errors="replace")):
            assert match in EMAIL_ALLOW, f"unexpected email {match} in {path}"
