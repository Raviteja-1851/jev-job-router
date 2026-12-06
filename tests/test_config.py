"""The example config is the documented default."""

from pathlib import Path

from jev_router.config import DEFAULT_CONFIG, load_config


def test_example_yaml_matches_builtin_defaults():
    cfg = load_config(Path("config.example.yaml"))
    assert cfg == DEFAULT_CONFIG


def test_partial_yaml_keeps_other_defaults(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("pay:\n  minimum_usd: 120000\n", encoding="utf-8")
    cfg = load_config(path)
    assert cfg.min_pay_usd == 120000
    assert cfg.degree == "masters"
    assert cfg.needs_sponsorship is True
    assert cfg.model == "jev-latest"
