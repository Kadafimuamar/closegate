"""Every shipped starter policy must load through the engine's loader (#88).

The starter policies under ``documentation/policy-library`` are written in
the 1.0 shape (``always_human_accounts``, ``no_auto_confirm_match_types``,
bare-tag/null ``account_sensitivity`` values, per-entity materiality
overrides). ``load_policy`` migrates 1.0 -> 1.1 before validating, so these
files must come out the other side as valid 1.1 policies with their intent
preserved — not rejected as extra keys.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from closegate_engine.policy_yaml import load_policy

REPO_ROOT = Path(__file__).resolve().parent.parent
STARTER_DIR = REPO_ROOT / "documentation" / "policy-library" / "starter-policies" / "yaml"
STARTERS = sorted(STARTER_DIR.glob("*.yaml"))


def test_starter_policies_are_shipped():
    assert STARTERS, f"no starter policies found under {STARTER_DIR}"


@pytest.mark.parametrize("path", STARTERS, ids=lambda p: p.name)
def test_starter_policy_loads(path: Path, tmp_path: Path):
    loaded = load_policy(path, tmp_path)
    assert loaded is not None
    assert loaded.policy.version == "1.1"

    raw = yaml.safe_load(path.read_text())
    # always_human_accounts intent survives as forced-human sensitivity.
    for code in raw.get("always_human_accounts") or []:
        assert str(code) in loaded.policy.account_sensitivity
    # no_auto_confirm_match_types intent survives as strategy flags.
    strategies = {s.name: s.auto_confirm for s in loaded.policy.strategies}
    for name in raw.get("no_auto_confirm_match_types") or []:
        assert strategies[name] is False
    # Per-entity materiality overrides survive in the top-level map.
    for entity in raw.get("entities") or []:
        overrides = entity.get("overrides") or {}
        if "materiality_threshold_usd" in overrides:
            migrated = loaded.policy.entity_materiality_overrides[entity["entity_id"]]
            assert str(migrated) == str(overrides["materiality_threshold_usd"])
