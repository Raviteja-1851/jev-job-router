"""Staffing-agency, C2C, and duplicate-repost detection."""

from jev_router.gate import is_staffing_twin, looks_like_staffing, precheck
from tests.helpers import posting


def test_staffing_phrases_and_segment():
    assert looks_like_staffing(posting(description="This is a C2C role for a client."))
    assert looks_like_staffing(posting(description="Contract-to-hire through our recruiting firm."))
    assert looks_like_staffing(
        posting(company_segment="staffing_agency", description="Build agents.")
    )
    assert not looks_like_staffing(posting())


def test_precheck_skips_c2c():
    result = precheck(posting(description="W2 or C2C. " + ("Build LLM agents. " * 20)), {}, None)
    assert result["verdict"] == "SKIP"
    assert result["code"] == "staffing"


def test_staffing_twin_matches_a_repost_and_not_a_common_title():
    excl = {
        "companies": {"northwind labs"},
        "titles": {"ai engineer", "agentic workflow specialist"},
        "title_locs": {
            ("ai engineer", "austin, tx"),
            ("agentic workflow specialist", "austin, tx"),
        },
    }
    agency = posting(
        company="Fabrikam Recruiting",
        company_segment="staffing_agency",
        description="Build LLM agents for a client team in town.",
    )
    assert is_staffing_twin(agency, excl)
    assert precheck(agency, {}, excl)["code"] == "staffing"

    same_common_title = posting(company="Fabrikam Robotics", description=posting()["description"])
    assert not is_staffing_twin(same_common_title, excl)

    rare = posting(
        company="Fabrikam Robotics",
        title="Agentic Workflow Specialist",
        description=posting()["description"],
    )
    assert is_staffing_twin(rare, excl)
