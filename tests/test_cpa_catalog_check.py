"""Contract tests for scripts/cpa_catalog_check.py.

The checker exists to collapse the manual six-place catalog edit listed in
docs/runbooks/cpa-catalog-change-checklist.md into one local command. These
tests pin the two properties that make it worth running: it passes on the
current repository, and it fails on the drift shapes a real catalog mistake
produces.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import cpa_catalog_check


def test_current_repository_catalog_is_consistent() -> None:
    assert cpa_catalog_check.check() == []


def test_derived_lanes_match_the_deployable_admission_config() -> None:
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    admission = json.loads(
        cpa_catalog_check.ADMISSION_CONFIG.read_text(encoding="utf-8")
    )
    derived = cpa_catalog_check.derive_lanes(manifest, [])
    deployed = {lane["name"]: lane["models"] for lane in admission["lanes"]}
    assert derived == deployed


def test_plugin_lanes_use_their_own_realm_not_a_union() -> None:
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    # The CN lane carries the paid primary (external name deepseek-v4.1-flash-wb
    # since the 2026-12-22 user directive that also retired hy4flash and
    # mimo-v2.6-pro to tombstones, opened minimax-m3.1-flash on both
    # providers, and opened kimi-k3.2-flash on trae; the 2026-12-24 user
    # directive opened the kimi-k3.2-flash-wb variant;
    # deepseek-v4.1-flash-1214 was retired 2026-12-17, user directive).
    assert cpa_catalog_check.plugin_lane_models(
        manifest, "workbuddy-provider", "cn"
    ) == [
        "deepseek-v4.1-flash",
        "glm-5.3-flash",
        "kimi-k3.2-flash",
        "minimax-m3.1-flash",
    ]
    assert cpa_catalog_check.plugin_lane_models(
        manifest, "traework-provider", "cn"
    ) == [
        "deepseek-v4.1-flash",
        "glm-5.3-flash",
        "kimi-k3.2-flash",
        "minimax-m3.1-flash",
    ]
    assert (
        cpa_catalog_check.plugin_lane_models(manifest, "workbuddy-ai-provider", "intl")
        is None
    )
    assert (
        cpa_catalog_check.plugin_lane_models(manifest, "workbuddy-provider", "missing")
        is None
    )
    errors: list[str] = []
    derived = cpa_catalog_check.derive_lanes(manifest, errors)
    assert errors == []
    assert derived["workbuddy-oauth"] == [
        "deepseek-v4.1-flash-wb",
        "glm-5.3-flash-wb",
        "kimi-k3.2-flash-wb",
        "minimax-m3.1-flash-wb",
    ]
    assert "workbuddy-intl-oauth" not in derived
    # Synthetic multi-realm isolation check (fork alias unfolding).
    synthetic = json.loads(json.dumps(manifest))
    synthetic["plugin_routes"].append(
        {
            "provider": "workbuddy-ai-provider",
            "realm": "intl",
            "models": ["deepseek-v4.1-flash-sg"],
        }
    )
    synthetic["oauth_model_aliases"]["workbuddy-ai-provider"] = [
        {
            "name": "deepseek-v4.1-flash-sg",
            "alias": "deepseek-v4.1-flash-intl",
            "fork": True,
        }
    ]
    intl_models = cpa_catalog_check.plugin_lane_models(
        synthetic, "workbuddy-ai-provider", "intl"
    )
    assert intl_models == ["deepseek-v4.1-flash-sg"]
    assert cpa_catalog_check.plugin_lane_aliases(
        synthetic, "workbuddy-ai-provider", intl_models
    ) == ["deepseek-v4.1-flash-intl", "deepseek-v4.1-flash-sg"]


def test_missing_lane_source_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        cpa_catalog_check.LANE_SOURCES,
        "ghost-lane",
        ("oauth_route", "does-not-exist"),
    )
    errors = cpa_catalog_check.check()
    assert any("ghost-lane" in error for error in errors)


def test_lane_model_drift_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    original = cpa_catalog_check.derive_lanes

    def drifted(manifest: dict[str, object], errors: list[str]) -> dict[str, list[str]]:
        lanes = original(manifest, errors)
        lanes["chatgpt-oauth"] = list(lanes["chatgpt-oauth"]) + ["ghost-model"]
        return lanes

    monkeypatch.setattr(cpa_catalog_check, "derive_lanes", drifted)
    errors = cpa_catalog_check.check()
    assert any("ghost-model" in error for error in errors)


def test_deployed_guardrail_lane_tables_must_match_the_manifest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both deployed copies carry a hand-kept lane table.

    The checklist calls those tables an intentional independent oracle, but
    nothing verified that they still match the manifest. A catalog change that
    updates the manifest, the admission config and the test oracle while missing
    one deployed copy failed only at -Apply or in the doctor, against a live
    host -- which is exactly the six-place edit the checker exists to collapse.
    """
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    # The chatgpt-oauth lane emptied on 2026-12-12 (account removal), so the
    # live lane shape this test exercises comes from a synthetic derivation:
    # inject two historical aliases the same way test_lane_model_drift_is_reported
    # injects a ghost, keeping the oracle independent of the production lane.
    original = cpa_catalog_check.derive_lanes

    def synthetic(
        manifest_arg: dict[str, object], errors: list[str]
    ) -> dict[str, list[str]]:
        lanes = original(manifest_arg, errors)
        lanes[cpa_catalog_check.CHOICE_LANE] = ["gpt-6-luna", "gpt-6.1-sol"]
        return lanes

    monkeypatch.setattr(cpa_catalog_check, "derive_lanes", synthetic)
    derived = synthetic(manifest, [])
    lane = cpa_catalog_check.CHOICE_LANE
    live = derived[lane]
    assert len(live) >= 2, live

    doctor = cpa_catalog_check.DEPLOYED_LANE_TABLES[-1]
    original_text = doctor.read_text(encoding="utf-8")
    body = (
        'expected = {\n    "'
        + lane
        + '": [\n'
        + "".join(f'        "{name}",\n' for name in live[:-1])
        + "    ],\n}\n"
    )
    assert 'expected = {\n    "' + lane + '":' in original_text, "anchor changed"
    start = original_text.index('expected = {\n    "' + lane + '":')
    end = original_text.index("\n}\n", start) + 3
    broken = original_text[:start] + body + original_text[end:]
    target = tmp_path / "cpa-guardrail-doctor.sh"
    target.write_text(broken, encoding="utf-8")

    monkeypatch.setattr(cpa_catalog_check, "DEPLOYED_LANE_TABLES", (target,))
    errors = cpa_catalog_check.check()
    assert any(lane in error and live[-1] in error for error in errors), errors


def test_lane_that_serves_and_tombstones_the_same_name_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    manifest["oauth_exclusions"] = list(manifest["oauth_exclusions"]) + ["gpt-6-luna"]
    # The chatgpt-oauth lane emptied on 2026-12-12, so serving the name needs
    # a synthetic route model injected into the drifted manifest copy.
    for route in manifest["oauth_routes"]:
        if route.get("admission_lane") == cpa_catalog_check.CHOICE_LANE:
            route["models"] = [{"name": "gpt-6-luna", "alias": "gpt-6-luna"}]
    drifted = tmp_path / "cpa_provider_routes.json"
    drifted.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(cpa_catalog_check, "MANIFEST", drifted)
    errors = cpa_catalog_check.check()
    assert any("gpt-6-luna" in error and "tombstones" in error for error in errors)


def test_entry_points_must_offer_every_live_alias(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The other direction of the choice-site check.

    Only the "retired name must not be offered" half existed, so when
    gpt-6.1-sol/terra were revived on 2026-11-14 the manifest gained two aliases
    while the three operator entry points kept offering the previous two: the
    gateway served names an operator could not select. The chatgpt-oauth lane
    emptied on 2026-12-12, so the live set here comes from the same synthetic
    derivation the deployed-tables test uses.
    """
    original = cpa_catalog_check.derive_lanes

    def synthetic(
        manifest_arg: dict[str, object], errors: list[str]
    ) -> dict[str, list[str]]:
        lanes = original(manifest_arg, errors)
        lanes[cpa_catalog_check.CHOICE_LANE] = ["gpt-6-luna", "gpt-6.1-sol"]
        return lanes

    monkeypatch.setattr(cpa_catalog_check, "derive_lanes", synthetic)
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    derived = synthetic(manifest, [])
    live = derived[cpa_catalog_check.CHOICE_LANE]
    assert len(live) >= 2, live

    # An entry point offering only the first live alias is behind the manifest.
    entry = tmp_path / "entry.py"
    entry.write_text(
        'parser.add_argument("--model", choices=("' + live[0] + '"))',
        encoding="utf-8",
    )
    monkeypatch.setattr(cpa_catalog_check, "CHOICE_SITES", (entry,))
    errors = cpa_catalog_check.check()
    assert any(
        "does not offer live" in error and live[-1] in error for error in errors
    ), errors

    # Offering all of them clears the finding.
    entry.write_text(
        'parser.add_argument("--model", choices=('
        + ", ".join(f'"{name}"' for name in live)
        + "))",
        encoding="utf-8",
    )
    assert not any(
        "does not offer live" in error for error in cpa_catalog_check.check()
    )


def test_retired_name_in_an_entry_point_choice_is_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    derived = cpa_catalog_check.derive_lanes(manifest, [])
    retired = sorted(
        cpa_catalog_check.tombstones(manifest)
        - cpa_catalog_check.live_aliases(manifest, derived)
    )[0]
    entry = tmp_path / "entry.py"
    body = 'parser.add_argument("--model", choices=("' + retired + '"))'
    entry.write_text(body, encoding="utf-8")
    monkeypatch.setattr(cpa_catalog_check, "CHOICE_SITES", (entry,))
    errors = cpa_catalog_check.check()
    assert any(retired in error for error in errors)


def test_local_cockpit_policy_cannot_retire_a_live_alias(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The probe alias must be a still-live one: deepseek-v4.1-flash-oc
    # retired with the OpenCode slot on 2026-11-20 and would silently pass.
    policy = tmp_path / "cockpit_local_provider_policy.json"
    policy.write_text(
        json.dumps({"retired_hosts": [], "retired_models": ["glm-5.3-flash"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(cpa_catalog_check, "COCKPIT_POLICY", policy)
    errors = cpa_catalog_check.check()
    assert any(
        "glm-5.3-flash" in error and "retired_models" in error for error in errors
    ), errors


def test_context_overrides_must_match_live_manifest_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    overrides = tmp_path / "codex-model-context-overrides.json"
    overrides.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "models": [
                    {
                        "slug": "hy4free",
                        "context_window": 1000000,
                        "max_context_window": 1000000,
                        "auto_compact_token_limit": 900000,
                    },
                    {
                        # Still-live alias with a manifest pin (slot-1
                        # gpt-6-astra pins 272000): gpt-6.1-sol lost its pin
                        # with the 2026-12-12 lane removal and would take the
                        # not-a-live-alias path instead of the mismatch one.
                        "slug": "gpt-6-astra",
                        "context_window": 999000,
                        "max_context_window": 999000,
                        "auto_compact_token_limit": 899100,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cpa_catalog_check, "CONTEXT_OVERRIDES", overrides)
    errors = cpa_catalog_check.check()
    assert any("hy4free" in error for error in errors), errors
    assert any("gpt-6-astra" in error and "272000" in error for error in errors), errors

    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    manifest["oauth_settings"]["workbuddy-provider"] = [
        entry
        for entry in manifest["oauth_settings"]["workbuddy-provider"]
        if entry.get("name") != "minimax-m3.1-flash"
    ]
    unpinned = tmp_path / "cpa_provider_routes.json"
    unpinned.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.undo()
    monkeypatch.setattr(cpa_catalog_check, "MANIFEST", unpinned)
    errors = cpa_catalog_check.check()
    assert any(
        "minimax-m3.1-flash" in error and "no max-context-length" in error
        for error in errors
    ), errors

    missing_astra = json.loads(
        cpa_catalog_check.CONTEXT_OVERRIDES.read_text(encoding="utf-8")
    )
    missing_astra["models"] = [
        entry
        for entry in missing_astra["models"]
        if entry.get("slug") != "gpt-6.2-astra"
    ]
    overrides.write_text(json.dumps(missing_astra), encoding="utf-8")
    monkeypatch.undo()
    monkeypatch.setattr(cpa_catalog_check, "CONTEXT_OVERRIDES", overrides)
    errors = cpa_catalog_check.check()
    assert any(
        "gpt-6.2-astra" in error and "missing from desktop context overrides" in error
        for error in errors
    ), errors


def test_context_overrides_compact_threshold_must_be_int_within_ceiling(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    overrides = tmp_path / "codex-model-context-overrides.json"
    overrides.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "models": [
                    {
                        # Still-live alias: deepseek-v4.1-flash-oc retired with
                        # the OpenCode slot on 2026-11-20 and would take the
                        # not-a-live-alias path instead of the ceiling one.
                        "slug": "glm-5.3-flash",
                        "context_window": 1000000,
                        "max_context_window": 1000000,
                        "auto_compact_token_limit": 900001,
                    },
                    {
                        "slug": "deepseek-v4.1-flash-wb",
                        "context_window": 1000000,
                        "max_context_window": 1000000,
                        "auto_compact_token_limit": "256000",
                    },
                    {
                        # A still-live alias (the deepseek/glm/gemini slugs above
                        # are all declared lanes); a retired slug would take the
                        # not-a-live-alias path instead of the ceiling one.
                        "slug": "claude-sonnet-5-5-high",
                        "context_window": 1000000,
                        "max_context_window": 1000000,
                        "auto_compact_token_limit": 256000,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cpa_catalog_check, "CONTEXT_OVERRIDES", overrides)
    errors = cpa_catalog_check.check()
    assert any(
        "glm-5.3-flash" in error and "between 1 and 900000" in error for error in errors
    ), errors
    assert any(
        "auto_compact_token_limit='256000'" in error
        and "deepseek-v4.1-flash-wb'" in error
        for error in errors
    ), errors
    assert not any(
        "claude-sonnet-5-5-high" in error and "auto_compact_token_limit" in error
        for error in errors
    ), errors


def test_sync_repairs_drifted_derived_files_in_sandbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manifest = json.loads(cpa_catalog_check.MANIFEST.read_text(encoding="utf-8"))
    manifest_copy = tmp_path / "cpa_provider_routes.json"
    manifest_copy.write_text(json.dumps(manifest), encoding="utf-8")

    admission = json.loads(
        cpa_catalog_check.ADMISSION_CONFIG.read_text(encoding="utf-8")
    )
    admission["lanes"][0]["models"] = ["drifted-model"]
    admission_copy = tmp_path / "cpa-admission.json"
    admission_copy.write_text(json.dumps(admission), encoding="utf-8")

    overrides = json.loads(
        cpa_catalog_check.CONTEXT_OVERRIDES.read_text(encoding="utf-8")
    )
    overrides["models"].append(
        {
            "slug": "retired-phantom",
            "context_window": 128000,
            "max_context_window": 128000,
            "auto_compact_token_limit": 64000,
        }
    )
    overrides_copy = tmp_path / "codex-model-context-overrides.json"
    overrides_copy.write_text(json.dumps(overrides), encoding="utf-8")

    apply_copy = tmp_path / "cpa-guardrail-apply.sh"
    apply_copy.write_text(
        cpa_catalog_check.DEPLOYED_LANE_TABLES[0]
        .read_text(encoding="utf-8")
        .replace("glm-5.3-flash", "drifted-model"),
        encoding="utf-8",
    )
    doctor_copy = tmp_path / "cpa-guardrail-doctor.sh"
    doctor_copy.write_text(
        cpa_catalog_check.DEPLOYED_LANE_TABLES[1]
        .read_text(encoding="utf-8")
        .replace("glm-5.3-flash", "drifted-model"),
        encoding="utf-8",
    )
    expectations_copy = tmp_path / "cpa_catalog_expectations.py"
    expectations_copy.write_text(
        cpa_catalog_check.EXPECTATIONS.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    monkeypatch.setattr(cpa_catalog_check, "MANIFEST", manifest_copy)
    monkeypatch.setattr(cpa_catalog_check, "ADMISSION_CONFIG", admission_copy)
    monkeypatch.setattr(cpa_catalog_check, "CONTEXT_OVERRIDES", overrides_copy)
    monkeypatch.setattr(
        cpa_catalog_check, "DEPLOYED_LANE_TABLES", (apply_copy, doctor_copy)
    )
    monkeypatch.setattr(cpa_catalog_check, "EXPECTATIONS", expectations_copy)

    assert cpa_catalog_check.check() != []
    changed = cpa_catalog_check.sync()
    # The drift set covers admission, overrides and the two deployed tables.
    # The expectations file used to be the fifth drifted member, but the
    # sync-managed expectation blocks (OAUTH_ROUTE_ALIASES and the tombstone
    # lists) all went empty with the 2026-12-12 chatgpt-oauth lane removal, so
    # there is no sync-managed literal left to drift inside it.
    assert len(changed) == 4
    assert cpa_catalog_check.check() == []
    assert cpa_catalog_check.sync() == []


def test_delegated_cn_models_drift_detected_and_policy_synced(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    policy_copy = tmp_path / "cpa_policy.py"
    policy_copy.write_text(
        cpa_catalog_check.POLICY_FILE.read_text(encoding="utf-8").replace(
            '"minimax-m3.1-flash-wb",', '"drifted-cn-model",'
        ),
        encoding="utf-8",
    )
    apply_copy = tmp_path / "cpa-guardrail-apply.sh"
    apply_copy.write_text(
        cpa_catalog_check.GUARDRAIL_APPLY_FILE.read_text(encoding="utf-8").replace(
            '"alias": "minimax-m3.1-flash-wb",', '"alias": "drifted-cn-model",'
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(cpa_catalog_check, "POLICY_FILE", policy_copy)
    monkeypatch.setattr(cpa_catalog_check, "GUARDRAIL_APPLY_FILE", apply_copy)

    errors = cpa_catalog_check.check()
    assert any("aliyun_cn_models" in err for err in errors), errors
    assert any("aliyun-cn-cpa models" in err for err in errors), errors

    # sync() repairs cpa_policy.py automatically; apply.sh stays flagged.
    changed = cpa_catalog_check.sync()
    assert policy_copy in changed
    after_errors = cpa_catalog_check.check()
    assert not any("aliyun_cn_models" in err for err in after_errors), after_errors
    assert any("aliyun-cn-cpa models" in err for err in after_errors), after_errors
