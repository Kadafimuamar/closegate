"""Tests for the M5.4 policy.yaml schema-version codemod."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from closegate_policy.migrations import (
    Migration,
    latest_version,
    migrate_dict,
    migrate_file,
    register,
    registered_migrations,
)

# ---------------------------------------------------------------------------
# Registry sanity
# ---------------------------------------------------------------------------


def test_at_least_one_migration_registered():
    chain = registered_migrations()
    assert chain, "expected the built-in 1.0 → 1.1 migration to be registered"
    assert chain[0].from_version == "1.0"


def test_chain_is_contiguous():
    """Each migration's `to_version` must be the next one's `from_version`."""
    chain = registered_migrations()
    for prev, nxt in zip(chain, chain[1:], strict=False):
        assert prev.to_version == nxt.from_version, (
            f"Gap in migration chain: {prev.from_version}→{prev.to_version} "
            f"then {nxt.from_version}→{nxt.to_version}"
        )


# ---------------------------------------------------------------------------
# 1.0 → 1.1 migration behavior
# ---------------------------------------------------------------------------


def test_migrate_v1_0_adds_reporting_framework():
    upgraded, summary = migrate_dict({"version": "1.0"})
    assert upgraded["reporting_framework"] == "GAAP"
    assert any("reporting_framework" in c for c in summary.changes)


def test_migrate_v1_0_adds_tier_routes():
    upgraded, _ = migrate_dict({"version": "1.0"})
    routes = upgraded["automation_tier_routes"]
    assert routes["T0"]["auto"] is True
    assert routes["T2"]["require_distinct_actor"] is True
    assert routes["T3"]["require_two_humans"] is True


def test_migrate_v1_0_coerces_threshold_to_string():
    upgraded, _ = migrate_dict(
        {
            "version": "1.0",
            "materiality_threshold_usd": 25000,  # int — must become string
        }
    )
    assert upgraded["materiality_threshold_usd"] == "25000"
    assert isinstance(upgraded["materiality_threshold_usd"], str)


def test_migrate_v1_0_preserves_user_customizations():
    """A custom field on the input must round-trip untouched."""
    upgraded, _ = migrate_dict(
        {
            "version": "1.0",
            "description": "My custom policy",
            "constraint_hard_rules": ["no auto-confirm above $5,000"],
            "account_sensitivity": {"1030": {"reason": "customer funds"}},
        }
    )
    assert upgraded["description"] == "My custom policy"
    assert upgraded["constraint_hard_rules"] == ["no auto-confirm above $5,000"]
    assert upgraded["account_sensitivity"] == {"1030": {"reason": "customer funds"}}


def test_migrate_v1_0_does_not_overwrite_existing_reporting_framework():
    upgraded, _ = migrate_dict(
        {
            "version": "1.0",
            "reporting_framework": "IFRS",  # already set
        }
    )
    assert upgraded["reporting_framework"] == "IFRS"


# ---------------------------------------------------------------------------
# Idempotency + no-op
# ---------------------------------------------------------------------------


def test_migrate_at_latest_is_noop():
    target = latest_version()
    _, summary = migrate_dict({"version": target})
    assert summary.no_op is True
    assert summary.from_version == target
    assert summary.to_version == target


def test_migrate_twice_produces_same_result():
    first, _ = migrate_dict({"version": "1.0"})
    second, summary = migrate_dict(first)
    assert first == second
    assert summary.no_op is True


# ---------------------------------------------------------------------------
# Walker error paths
# ---------------------------------------------------------------------------


def test_unknown_from_version_raises():
    with pytest.raises(ValueError, match="No migration registered from"):
        migrate_dict({"version": "0.1"})


# ---------------------------------------------------------------------------
# File I/O
# ---------------------------------------------------------------------------


def test_migrate_file_writes_backup_and_upgrades(tmp_path: Path):
    policy_path = tmp_path / "policy.yaml"
    policy_path.write_text(
        yaml.safe_dump(
            {
                "version": "1.0",
                "description": "Test policy",
                "materiality_threshold_usd": 10000,
            }
        )
    )

    summary = migrate_file(policy_path)
    assert summary.no_op is False
    assert summary.from_version == "1.0"
    assert summary.to_version == "1.1"

    upgraded = yaml.safe_load(policy_path.read_text())
    assert upgraded["version"] == "1.1"
    assert upgraded["reporting_framework"] == "GAAP"

    backup = policy_path.with_suffix(".yaml.v1.0.bak")
    assert backup.is_file()
    backup_content = yaml.safe_load(backup.read_text())
    assert backup_content["version"] == "1.0"


def test_migrate_file_dry_run_writes_nothing(tmp_path: Path):
    policy_path = tmp_path / "policy.yaml"
    original = yaml.safe_dump({"version": "1.0", "description": "x"})
    policy_path.write_text(original)

    summary = migrate_file(policy_path, dry_run=True)
    assert summary.no_op is False
    assert summary.changes  # has changes to report
    assert policy_path.read_text() == original  # untouched
    assert not policy_path.with_suffix(".yaml.v1.0.bak").exists()


def test_migrate_file_at_latest_is_noop(tmp_path: Path):
    policy_path = tmp_path / "policy.yaml"
    policy_path.write_text(yaml.safe_dump({"version": latest_version()}))

    summary = migrate_file(policy_path)
    assert summary.no_op is True
    assert not policy_path.with_suffix(f".yaml.v{latest_version()}.bak").exists()


# ---------------------------------------------------------------------------
# Registry extension (adopters add custom migrations)
# ---------------------------------------------------------------------------


def test_register_appends_to_chain():
    """Smoke: third-party migration registers and shows up in the chain."""
    initial_count = len(registered_migrations())

    custom = Migration(
        from_version="9.0",
        to_version="9.1",
        description="test-only",
        apply=lambda p: ({**p, "version": "9.1"}, ["test change"]),
    )
    register(custom)
    try:
        chain = registered_migrations()
        assert len(chain) == initial_count + 1
        assert chain[-1] is custom
    finally:
        # Registry mutation is module-global; pop the test migration
        # so it doesn't leak into other tests.
        registered_migrations()  # touch (to assert above)
        from closegate_policy import migrations as _m

        _m._MIGRATIONS.pop()


# ---------------------------------------------------------------------------
# Legacy starter-policy keys (1.0 shape shipped in documentation/policy-library)
# ---------------------------------------------------------------------------


def test_migrate_v1_0_translates_legacy_starter_keys():
    upgraded, summary = migrate_dict(
        {
            "version": "1.0",
            "materiality_threshold_usd": "10000",
            "account_sensitivity": {
                "1110": None,
                "2300": "tax_sensitive",
                "2400": "payroll",
            },
            "always_human_accounts": ["5030", "2400"],
            "no_auto_confirm_match_types": ["fuzzy_match", "multi_to_one"],
            "entities": [
                {
                    "entity_id": "us-parent",
                    "timezone": "America/New_York",
                    "overrides": {"materiality_threshold_usd": "10000"},
                }
            ],
        }
    )
    assert upgraded["version"] == "1.1"
    assert "always_human_accounts" not in upgraded
    assert "no_auto_confirm_match_types" not in upgraded
    # null = unrestricted (dropped); bare tags become T2 with the tag as reason.
    assert "1110" not in upgraded["account_sensitivity"]
    assert upgraded["account_sensitivity"]["2300"] == {
        "tier_override": "T2",
        "reason": "tax_sensitive",
    }
    # always_human folds in without overwriting the existing 2400 entry.
    assert upgraded["account_sensitivity"]["5030"]["tier_override"] == "T2"
    assert upgraded["account_sensitivity"]["2400"]["reason"] == "payroll"
    strategies = {s["name"]: s["auto_confirm"] for s in upgraded["strategies"]}
    assert strategies == {"fuzzy_match": False, "multi_to_one": False}
    assert upgraded["entities"] == [
        {"entity_id": "us-parent", "timezone": "America/New_York"}
    ]
    assert upgraded["entity_materiality_overrides"] == {"us-parent": "10000"}
    assert summary.changes


def test_migrate_v1_0_keeps_unknown_entity_overrides_for_loader_to_reject():
    upgraded, _ = migrate_dict(
        {
            "version": "1.0",
            "entities": [
                {"entity_id": "us-parent", "overrides": {"unknown_key": "x"}}
            ],
        }
    )
    assert upgraded["entities"][0]["overrides"] == {"unknown_key": "x"}
    assert "entity_materiality_overrides" not in upgraded
