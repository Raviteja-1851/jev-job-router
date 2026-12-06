"""Download public USCIS H-1B Employer Data Hub CSVs.

The files are large employer aggregates. They are written under ``data/h1b/``
and must not be committed. Nothing in this module reads a résumé or an API key.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import urllib.request
from pathlib import Path

USCIS_CSV = "https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-{year}.csv"
DEFAULT_YEARS = (2023, 2022, 2021)
USER_AGENT = "jev-router/h1b-download (public USCIS H-1B Employer Data Hub)"


def uscis_csv_url(year: int) -> str:
    return USCIS_CSV.format(year=int(year))


def _looks_like_hub_csv(payload: bytes) -> bool:
    head = payload[:400].decode("utf-8", errors="replace").lstrip("\ufeff")
    first = head.splitlines()[0] if head else ""
    return "Employer" in first and "Approval" in first


def download_year(year: int, dest_dir: Path, timeout: float = 120.0) -> Path:
    """Download one fiscal-year CSV. Raises ``SystemExit`` on a bad response."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    url = uscis_csv_url(year)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except OSError as exc:
        raise SystemExit(f"Could not download FY{year} from {url}: {exc}") from exc
    if not _looks_like_hub_csv(payload):
        raise SystemExit(f"FY{year} download from {url} was not an H-1B Employer Data Hub CSV.")
    target = dest_dir / f"h1b_datahubexport-{year}.csv"
    with tempfile.NamedTemporaryFile(dir=dest_dir, delete=False) as handle:
        handle.write(payload)
        temporary = Path(handle.name)
    temporary.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download public USCIS H-1B Employer Data Hub CSVs."
    )
    parser.add_argument(
        "--years",
        type=int,
        nargs="+",
        default=list(DEFAULT_YEARS),
        help="Fiscal years to download (default: 2023 2022 2021).",
    )
    parser.add_argument(
        "--dest",
        default="data/h1b",
        help="Directory for the CSVs (default: data/h1b, gitignored).",
    )
    args = parser.parse_args(argv)
    dest = Path(args.dest)
    for year in args.years:
        path = download_year(year, dest)
        print(f"Wrote {path} ({path.stat().st_size} bytes)")
    print("These files stay local. Do not commit them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
