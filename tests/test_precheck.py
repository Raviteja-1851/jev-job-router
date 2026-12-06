"""Sponsorship, internship, thin text, and excluded-employer gates."""

from dataclasses import replace

from jev_router.config import DEFAULT_CONFIG
from jev_router.gate import precheck, tsenta_signals
from tests.helpers import posting


def test_no_sponsorship_clearance_and_citizenship():
    no_sponsor = tsenta_signals({"sponsorship": "no sponsorship"})
    assert precheck(posting(), no_sponsor, None)["code"] == "no_sponsor"
    clearance = tsenta_signals({"clearanceRequired": True})
    assert precheck(posting(), clearance, None)["code"] == "no_sponsor"
    citizen = tsenta_signals({"citizenOnly": True})
    assert precheck(posting(), citizen, None)["code"] == "no_sponsor"
    offered = tsenta_signals({"sponsorship": "will sponsor"})
    assert offered["sponsorship_label"] == "yes"
    assert precheck(posting(), offered, None)["code"] != "no_sponsor"


def test_sponsorship_gate_can_be_turned_off():
    cfg = replace(DEFAULT_CONFIG, needs_sponsorship=False)
    signals = tsenta_signals({"sponsorship": False, "citizenOnly": True, "clearanceRequired": True})
    assert precheck(posting(), signals, None, cfg)["code"] != "no_sponsor"


def test_excluded_company_is_config_not_a_hardcoded_name():
    cfg = replace(DEFAULT_CONFIG, excluded_companies=("Contoso Staffing",))
    result = precheck(posting(company="Contoso Staffing LLC"), {}, None, cfg)
    assert result["verdict"] == "SKIP"
    assert result["code"] == "excluded_company"
    assert precheck(posting(company="Northwind Labs"), {}, None, cfg)["code"] != "excluded_company"


def test_internship_and_future_grad_class():
    assert precheck(posting(title="AI Engineering Intern"), {}, None)["code"] == "intern_grad"
    assert precheck(posting(title="New College Grad 2027"), {}, None)["code"] == "intern_grad"
    assert precheck(posting(jobType="INTERNSHIP"), {}, None)["code"] == "intern_grad"
    assert (
        precheck(posting(title="AI Engineer", graduationEligibility="Class of 2026"), {}, None)[
            "code"
        ]
        != "intern_grad"
    )


def test_thin_description_is_unsure_not_apply():
    result = precheck(posting(description="AI role."), {}, None)
    assert result["verdict"] == "UNSURE"
    assert result["code"] == "thin_desc"


def test_text_years_override_structured_minimum():
    text = "Minimum qualifications: 8+ years of experience in software engineering. " + (
        "Details. " * 30
    )
    result = precheck(posting(description=text, yearsOfExperienceMin=2), {}, None)
    assert result["verdict"] == "SKIP"
    assert result["code"] == "years_5+"
    assert result["years_source"] == "posting text"
