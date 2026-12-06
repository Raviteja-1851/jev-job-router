"""Pay annualization and the configured salary floor."""

from dataclasses import replace

from jev_router.config import DEFAULT_CONFIG
from jev_router.gate import annual_pay_max_usd, precheck
from tests.helpers import posting


def test_annualizes_period_and_currency():
    assert (
        annual_pay_max_usd({"salaryMax": 80000, "salaryCurrency": "USD", "salaryPeriod": "yearly"})
        == 80000
    )
    assert (
        annual_pay_max_usd({"salaryMax": "40", "salaryCurrency": "USD", "salaryPeriod": "hourly"})
        == 40 * 2080
    )
    assert (
        annual_pay_max_usd({"salaryMax": 5000, "salaryCurrency": "USD", "salaryPeriod": "monthly"})
        == 60000
    )
    assert (
        annual_pay_max_usd({"salaryMax": 100000, "salaryCurrency": "INR", "salaryPeriod": "yearly"})
        == 1200
    )
    assert (
        annual_pay_max_usd({"salaryMin": 200000, "salaryCurrency": "USD", "salaryPeriod": "yearly"})
        is None
    )


def test_pay_floor_skips_below_default_and_ignores_missing_pay():
    low = precheck(posting(salaryMax=55000), {}, None)
    assert low["verdict"] == "SKIP"
    assert low["code"] == "low_pay"
    high = precheck(posting(salaryMax=90000), {}, None)
    assert high["code"] != "low_pay"
    missing = precheck(posting(salaryMax=None), {}, None)
    assert missing["code"] != "low_pay"


def test_pay_floor_follows_config():
    cfg = replace(DEFAULT_CONFIG, min_pay_usd=100000)
    result = precheck(posting(salaryMax=90000), {}, None, cfg)
    assert result["code"] == "low_pay"
    hourly = precheck(
        posting(salaryMax=30, salaryPeriod="hourly"),
        {},
        None,
    )
    assert hourly["code"] == "low_pay"
    assert annual_pay_max_usd({"salaryMax": 30, "salaryPeriod": "hourly"}) == 30 * 2080
