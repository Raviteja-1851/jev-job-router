"""US location parsing, including the DE = Delaware vs Germany edge."""

from jev_router.gate import classify_location_strings, classify_one_location, precheck
from tests.helpers import posting


def test_de_state_code_is_delaware_when_the_city_is_american():
    assert classify_one_location("Wilmington, DE") == "usa"
    assert classify_one_location("Dover, DE") == "usa"
    assert classify_one_location("Dover, Delaware") == "usa"


def test_de_state_code_is_germany_when_the_city_is_german():
    assert classify_one_location("Berlin, DE") == "outside_us"
    assert classify_one_location("Munich, DE") == "outside_us"
    assert classify_one_location("Frankfurt, Germany") == "outside_us"


def test_other_countries_and_remote_us():
    assert classify_one_location("Hyderabad, India") == "outside_us"
    assert classify_one_location("Toronto, Canada") == "outside_us"
    assert classify_one_location("London, UK") == "outside_us"
    assert classify_one_location("San Francisco, CA") == "usa"
    assert classify_one_location("Remote - USA") == "remote_us"
    assert classify_one_location("Remote, United States") == "remote_us"
    assert classify_one_location("Remote") == "uncertain"
    assert classify_one_location("") == "uncertain"


def test_mixed_us_and_foreign_sites_stay_hireable_in_the_us():
    assert classify_location_strings(["Seattle, WA", "Bengaluru, India"]) == "usa"


def test_precheck_skips_germany_and_keeps_delaware():
    germany = precheck(posting(location="Berlin, DE", locations=["Berlin, DE"]), {}, None)
    assert germany["verdict"] == "SKIP"
    assert germany["code"] == "location"
    delaware = precheck(posting(location="Wilmington, DE", locations=["Wilmington, DE"]), {}, None)
    assert delaware["code"] != "location"
    assert delaware["loc_class"] == "usa"
