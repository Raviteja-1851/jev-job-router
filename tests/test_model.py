"""Model calls are mocked. These tests do not touch the network."""

from dataclasses import replace
from types import SimpleNamespace

from jev_router.config import DEFAULT_CONFIG
from jev_router.scoring import evaluate_posting
from tests.helpers import posting

NOULS = (
    "sponsorship_blocker",
    "phd_required",
    "staffing_c2c",
    "intern_or_grad_2027",
    "disallowed_domain",
    "low_pay",
    "closed_expired",
    "defense_utility_gov",
)


def _choice(value: str) -> SimpleNamespace:
    return SimpleNamespace(choice=value, confidence=0.91)


def _response(
    verdict: str, fit: float, defense: float = 0.0, model: str = "jev-latest"
) -> SimpleNamespace:
    return SimpleNamespace(
        model=model,
        usage=SimpleNamespace(input_tokens=5000, output_tokens=80),
        choices={
            "verdict": _choice(verdict),
            "min_years": _choice("3-4"),
            "level": _choice("mid"),
            "usa_location": _choice("usa"),
        },
        nouls={
            key: SimpleNamespace(noul=defense if key == "defense_utility_gov" else 0.0)
            for key in NOULS
        },
        scores={"fit": SimpleNamespace(score=fit, confidence=0.88)},
    )


class FakeClient:
    def __init__(self, responses: list[SimpleNamespace]):
        self._responses = list(responses)
        self.models: list[str | None] = []

    def system_one(self, state, questions, model=None):
        self.models.append(model)
        return self._responses.pop(0)


def test_apply_uses_one_cheap_call_and_sponsorship_boost(tmp_path):
    client = FakeClient([_response("APPLY", 3.0)])
    record = evaluate_posting(
        client,
        posting(tsenta_sponsorship={"sponsorship": "yes"}),
        "Built LLM agents.",
        tmp_path,
        tmp_path / "decisions.jsonl",
        None,
        call_model=True,
    )
    assert client.models == [None]
    assert record["verdict"] == "APPLY"
    assert record["fit"] == 3.0
    assert record["rank_score"] == 3.35
    assert record["sponsor"] == "tsenta:yes"
    assert record["usage"]["input_tokens"] == 5000
    assert record["usage"]["approx_cost_usd"] == round(5000 * 0.042 / 1_000_000, 8)


def test_defense_penalty_lowers_rank_without_skipping(tmp_path):
    client = FakeClient([_response("APPLY", 3.0, defense=0.9)])
    record = evaluate_posting(
        client,
        posting(),
        "Built LLM agents.",
        tmp_path,
        tmp_path / "decisions.jsonl",
        None,
        call_model=True,
    )
    assert record["verdict"] == "APPLY"
    assert record["rank_score"] == 2.2


def test_unsure_escalates_only_when_configured(tmp_path):
    client = FakeClient([_response("UNSURE", 2.4), _response("APPLY", 3.2, model="jev-strong")])
    cfg = replace(DEFAULT_CONFIG, unsure_escalation_model="jev-strong")
    record = evaluate_posting(
        client,
        posting(),
        "Built LLM agents.",
        tmp_path,
        tmp_path / "decisions.jsonl",
        None,
        call_model=True,
        config=cfg,
    )
    assert client.models == [None, "jev-strong"]
    assert record["verdict"] == "APPLY"
    assert record["escalated"] is True
    assert record["usage"]["input_tokens"] == 10000

    quiet = FakeClient([_response("UNSURE", 2.4)])
    held = evaluate_posting(
        quiet,
        posting(),
        "Built LLM agents.",
        tmp_path,
        tmp_path / "quiet.jsonl",
        None,
        call_model=True,
    )
    assert quiet.models == [None]
    assert held["verdict"] == "UNSURE"
    assert "escalated" not in held


def test_deterministic_skip_does_not_call_the_model(tmp_path):
    client = FakeClient([])
    record = evaluate_posting(
        client,
        posting(location="Berlin, Germany", locations=["Berlin, Germany"]),
        "Built LLM agents.",
        tmp_path,
        tmp_path / "decisions.jsonl",
        None,
        call_model=True,
    )
    assert client.models == []
    assert record["verdict"] == "SKIP"
    assert record["skip_reason"] == "location"
