"""CLI behavior with the model client mocked. No network."""

import json
from types import SimpleNamespace

from jev_router.apikey import read_api_key
from jev_router.cli import main
from tests.helpers import LONG, posting


def test_api_key_comes_only_from_typesafe_env(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-not-used")
    monkeypatch.setenv("TYPESAFE_API_KEY_FILE", "/tmp/not-a-real-key")
    assert read_api_key() is None
    monkeypatch.setenv("TYPESAFE_API_KEY", "  test-key-not-real  ")
    assert read_api_key() == "test-key-not-real"


def test_missing_key_exits_before_any_client(tmp_path, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("OTHER_API_KEY", "should-not-be-read")
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps([posting()]), encoding="utf-8")

    def explode(*args, **kwargs):
        raise AssertionError("client constructed without TYPESAFE_API_KEY")

    monkeypatch.setattr("jev_router.cli.TypeSafeClient", explode)
    code = main([str(path), "--log", str(tmp_path / "decisions.jsonl"), "--h1b-dir", str(tmp_path)])
    assert code == 2


def test_print_ids_does_not_need_a_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps([posting(id="abc-1", description="short")]), encoding="utf-8")
    code = main(["--print-ids", str(path)])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ids"] == ["abc-1"]


def test_ranked_run_passes_env_key_and_strips_resume_pii(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TYPESAFE_API_KEY", "test-key-not-real")
    created: dict = {}
    seen: dict = {}

    class FakeClient:
        def __init__(self, **kwargs):
            created.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def system_one(self, state, questions, model=None):
            seen["state"] = state
            return SimpleNamespace(
                model="jev-latest",
                usage=SimpleNamespace(input_tokens=4800, output_tokens=40),
                choices={
                    "verdict": SimpleNamespace(choice="APPLY", confidence=0.9),
                    "min_years": SimpleNamespace(choice="3-4", confidence=0.9),
                    "level": SimpleNamespace(choice="mid", confidence=0.9),
                    "usa_location": SimpleNamespace(choice="usa", confidence=0.9),
                },
                nouls={
                    key: SimpleNamespace(noul=0.0)
                    for key in (
                        "sponsorship_blocker",
                        "phd_required",
                        "staffing_c2c",
                        "intern_or_grad_2027",
                        "disallowed_domain",
                        "low_pay",
                        "closed_expired",
                        "defense_utility_gov",
                    )
                },
                scores={"fit": SimpleNamespace(score=3.4, confidence=0.9)},
            )

    monkeypatch.setattr("jev_router.cli.TypeSafeClient", FakeClient)
    jobs = tmp_path / "jobs.json"
    jobs.write_text(json.dumps([posting(description=LONG)]), encoding="utf-8")
    resume = tmp_path / "resume.txt"
    resume.write_text(
        "Fictional candidate.\nPhone: 555-0100\nEmail: person@example.com\n"
        "Address: 1 Main Street\nBuilt sample agents.\n",
        encoding="utf-8",
    )
    code = main(
        [
            str(jobs),
            "--resume",
            str(resume),
            "--log",
            str(tmp_path / "decisions.jsonl"),
            "--h1b-dir",
            str(tmp_path),
            "--top",
            "5",
        ]
    )
    assert code == 0
    assert created["api_key"] == "test-key-not-real"
    assert created["model"] == "jev-latest"
    assert "555-0100" not in seen["state"]
    assert "person@example.com" not in seen["state"]
    assert "1 Main Street" not in seen["state"]
    assert "Built sample agents." in seen["state"]
    assert "APPLY" in capsys.readouterr().out


def test_precheck_only_skips_without_a_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    path = tmp_path / "jobs.json"
    path.write_text(
        json.dumps([posting(location="Berlin, Germany", locations=["Berlin, Germany"])]),
        encoding="utf-8",
    )
    code = main(
        [
            str(path),
            "--precheck-only",
            "--log",
            str(tmp_path / "decisions.jsonl"),
            "--h1b-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "SKIP" in out
    assert "location" in out
