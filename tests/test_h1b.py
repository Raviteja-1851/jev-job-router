"""Employer name matching against a tiny local CSV. No network."""

from jev_router.h1b import lookup_employer
from jev_router.h1b_download import _looks_like_hub_csv, uscis_csv_url

CSV = """Fiscal Year,Employer,Initial Approval,Initial Denial,Continuing Approval,Continuing Denial,NAICS,Tax ID,State,City,ZIP
2023,AMAZON COM SERVICES LLC,20,0,10,0,54,1111,WA,SEATTLE,98101
2023,AMAZON WEB SERVICES INC,5,0,5,0,54,1111,WA,SEATTLE,98101
2023,AMERICAN AIRLINES INC,50,0,50,0,48,2222,TX,FORT WORTH,76155
2023,META PLATFORMS INC,8,0,2,0,51,3333,CA,MENLO PARK,94025
2023,METLIFE INC,100,0,40,0,52,4444,NY,NEW YORK,10010
"""


def test_prefix_family_sums_amazon_and_skips_lookalikes(tmp_path):
    (tmp_path / "h1b_datahubexport-2023.csv").write_text(CSV, encoding="utf-8")
    amazon = lookup_employer("Amazon", data_dir=tmp_path, years=(2023,))
    assert amazon["approvals_recent"] == 40
    assert amazon["match_score"] == 100
    assert "AMAZON" in amazon["matched_name"].upper()

    airlines = lookup_employer("American Airlines", data_dir=tmp_path, years=(2023,))
    assert airlines["approvals_recent"] == 100
    assert "AIRLINES" in airlines["matched_name"].upper()

    # Four-character "Meta" must not fuzzy-hit MetLife or jump to Meta Platforms.
    meta = lookup_employer("Meta", data_dir=tmp_path, years=(2023,))
    assert meta["matched_name"] is None
    assert meta["approvals_recent"] == 0

    platforms = lookup_employer("Meta Platforms", data_dir=tmp_path, years=(2023,))
    assert platforms["approvals_recent"] == 10
    assert "METLIFE" not in platforms["matched_name"].upper()


def test_uscis_url_and_csv_guard():
    assert uscis_csv_url(2023) == (
        "https://www.uscis.gov/sites/default/files/document/data/h1b_datahubexport-2023.csv"
    )
    header = b'"Fiscal Year",Employer,"Initial Approval","Continuing Approval"\n'
    assert _looks_like_hub_csv(header)
    assert not _looks_like_hub_csv(b"<html><body>not a csv</body></html>")
