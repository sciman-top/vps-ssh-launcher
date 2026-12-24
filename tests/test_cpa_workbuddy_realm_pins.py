"""WorkBuddy client-surface contract after the 2026-11-17 luode0320 cutover.

The legacy models_cn/models_intl plugin pins died with the mmqz single
plugin. The client surface now has three cooperating layers, each pinned
here: (1) the route manifest's plugin_routes declare the upstream ids each
realm's dynamic catalog must keep narrowed to via oauth-excluded-models,
(2) the oauth_model_aliases fork bridge maps them to their client names,
and (3) deepseek-v4.1-flash-sg stays declared but closed dark — the INTL
plugin is disabled in config.yaml, so re-enabling is one enabled-flag flip.
The CN pool carries the paid primary (external name deepseek-v4.1-flash-wb
since the 2026-12-22 user directive renamed the bare deepseek external
name), the -wb aliased GLM pair (opened 2026-11-26), and the -wb aliased
minimax-m3.1-flash (opened 2026-12-22 user directive, the same one that
retired the hy4 flash tier's paid hy4flash pin and the bare/aliased
mimo-v2.6-pro pair to tombstones).
"""

from __future__ import annotations

import cpa_catalog_expectations
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "scripts" / "cpa_workbuddy_model_pins.ps1"
MANIFEST = ROOT / "scripts" / "remote" / "cpa_provider_routes.json"


def _manifest() -> dict:
    loaded = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_pin_scripts_reference_the_bridge_not_dead_plugin_keys() -> None:
    source = PINS.read_text(encoding="utf-8")
    assert "oauth_model_aliases" in source
    assert "workbuddy-ai-provider" in source
    # The dead mmqz plugin keys must not reappear in the tool that used to
    # write them.
    assert "models_cn" not in source
    assert "models_intl" not in source


def test_manifest_cn_plugin_pins_are_the_declared_set() -> None:
    routes = _manifest()["plugin_routes"]
    cn_by_provider = {r["provider"]: r for r in routes if r["realm"] == "cn"}
    assert set(cn_by_provider) == {"workbuddy-provider", "traework-provider"}
    wb = cn_by_provider["workbuddy-provider"]
    assert wb["models"] == [
        "deepseek-v4.1-flash",
        "glm-5.3-flash",
        "kimi-k3.2-flash",
        "minimax-m3.1-flash",
    ]
    assert wb["admission_lane"] == "workbuddy-oauth"
    trae = cn_by_provider["traework-provider"]
    assert trae["models"] == [
        "deepseek-v4.1-flash",
        "glm-5.3-flash",
        "kimi-k3.2-flash",
        "minimax-m3.1-flash",
    ]
    assert trae["admission_lane"] == "traework-oauth"


def test_minimax_m4_is_excluded_and_not_in_cn_pins() -> None:
    """2026-12-08 user directive closed minimax-m4: it stays out of CN pins
    and alias bridge, and is tombstoned in the plugin exclusion list. The
    2026-12-22 opening of minimax-m3.1-flash must not resurrect the m4
    generation."""
    manifest = _manifest()
    cn_models = [
        model
        for route in manifest["plugin_routes"]
        if route["realm"] == "cn"
        for model in route["models"]
    ]
    assert "minimax-m4" not in cn_models
    tombstones = manifest["plugin_exclusions"]["workbuddy-provider"]
    assert "minimax-m4" in tombstones
    assert "minimax-m4" in manifest["plugin_exclusions"]["traework-provider"]
    aliases = {
        entry["alias"].lower()
        for entries in (manifest.get("oauth_model_aliases") or {}).values()
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("alias"), str)
    }
    assert "minimax-m4" not in aliases


def test_hy4flash_and_mimo_are_retired_tombstones_2026_12_22() -> None:
    """The 2026-12-22 user directive retired the paid hy4flash pin and the
    bare/aliased mimo-v2.6-pro pair: both must stay out of CN pins, live in
    the exclusion tombstones of every provider that used to publish them,
    and the mimo -trae alias must be gone from the fork bridge."""
    manifest = _manifest()
    cn_models = [
        model
        for route in manifest["plugin_routes"]
        if route["realm"] == "cn"
        for model in route["models"]
    ]
    assert "hy4flash" not in cn_models
    assert "mimo-v2.6-pro" not in cn_models
    wb_tombstones = manifest["plugin_exclusions"]["workbuddy-provider"]
    trae_tombstones = manifest["plugin_exclusions"]["traework-provider"]
    assert "hy4flash" in wb_tombstones
    assert "mimo-v2.6-pro" in wb_tombstones
    assert "mimo-v2.6-pro" in trae_tombstones
    aliases = {
        entry["alias"].lower()
        for entries in (manifest.get("oauth_model_aliases") or {}).values()
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("alias"), str)
    }
    assert "mimo-v2.6-pro-trae" not in aliases
    assert "hy4flash-wb" not in aliases


def test_2026_12_22_openings_bridge_the_new_names() -> None:
    """The 2026-12-22 user directive opened kimi-k3.2-flash (trae alias
    first) and minimax-m3.1-flash (both providers), and renamed the deepseek
    wb external name; the 2026-12-24 follow-up opened the kimi -wb variant
    too, lifting the wb-side bare tombstone. The fork bridge must carry the
    kimi/minimax aliases on both lanes, the kimi/minimax tombstones must be
    lifted exactly on the publishing providers, and the deepseek rename
    must keep the upstream canonical while changing only the client name."""
    manifest = _manifest()
    wb_tombstones = manifest["plugin_exclusions"]["workbuddy-provider"]
    trae_tombstones = manifest["plugin_exclusions"]["traework-provider"]
    # kimi: tombstones lifted on both publishing providers (trae opened
    # 2026-12-22, wb alias 2026-12-24).
    assert "kimi-k3.2-flash" not in trae_tombstones
    assert "kimi-k3.2-flash" not in wb_tombstones
    # minimax m3.1: tombstones lifted on both publishing providers while the
    # m4 generation stays tombstoned.
    assert "minimax-m3.1-flash" not in wb_tombstones
    assert "minimax-m3.1-flash" not in trae_tombstones
    aliases = {
        entry["alias"]: entry["name"]
        for entries in (manifest.get("oauth_model_aliases") or {}).values()
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("alias"), str)
    }
    assert aliases["kimi-k3.2-flash-trae"] == "kimi-k3.2-flash"
    assert aliases["kimi-k3.2-flash-wb"] == "kimi-k3.2-flash"
    assert aliases["minimax-m3.1-flash-trae"] == "minimax-m3.1-flash"
    assert aliases["minimax-m3.1-flash-wb"] == "minimax-m3.1-flash"
    # deepseek rename: upstream canonical unchanged, external name is -wb.
    assert aliases["deepseek-v4.1-flash-wb"] == "deepseek-v4.1-flash"
    assert "deepseek-v4.1-flash" not in aliases  # canonical is never an alias name
    wb_models = next(
        r["models"]
        for r in manifest["plugin_routes"]
        if r["provider"] == "workbuddy-provider"
    )
    assert "deepseek-v4.1-flash" in wb_models


def test_manifest_intl_pin_is_retired() -> None:
    routes = _manifest()["plugin_routes"]
    intl = [r for r in routes if r["realm"] == "intl"]
    assert intl == []


def test_fork_bridge_drops_intl_channel_and_keeps_cn_aliases() -> None:
    aliases = _manifest()["oauth_model_aliases"]
    assert "workbuddy" not in aliases
    assert "workbuddy-ai-provider" not in aliases
    cn_aliases = {e["alias"]: e for e in aliases["workbuddy-provider"]}
    assert set(cn_aliases) == {
        "glm-5.3-flash-wb",
        "deepseek-v4.1-flash-wb",
        "kimi-k3.2-flash-wb",
        "minimax-m3.1-flash-wb",
    }


def test_hy4free_and_promo_pin_never_return_and_intl_stays_retired() -> None:
    """hy4free's upstream id died with the 2026-11-17 rename and must never
    resurface; the INTL lane stays retired; the hy4 flash tier was retired
    to a tombstone by the 2026-12-22 user directive (paid hy4flash included)
    — the promo id hy4flash-free is a tombstone too and neither may
    resurface."""

    routes = _manifest()
    assert "hy4free" not in routes["pooled_aliases"]
    assert "hy4flash-free" not in routes["pooled_aliases"]
    cn_models = [
        model
        for route in routes["plugin_routes"]
        if route["realm"] == "cn"
        for model in route["models"]
    ]
    assert "hy4flash" not in cn_models
    assert "hy4free" not in cn_models
    assert "hy4flash-free" not in cn_models
    tombstones = _manifest()["plugin_exclusions"]["workbuddy-provider"]
    assert "hy4flash-free" in tombstones
    assert "hy4flash" in tombstones
    models = cpa_catalog_expectations.WORKBUDDY_PLUGIN_MODELS
    admission_models = cpa_catalog_expectations.WORKBUDDY_PLUGIN_ADMISSION_MODELS
    assert "intl" not in models
    assert "intl" not in admission_models
    assert models["cn"][-1] == "minimax-m3.1-flash"
    assert admission_models["cn"][-1] == "minimax-m3.1-flash-wb"


def test_legacy_workbuddy_provider_route_is_gone() -> None:
    routes = _manifest()["plugin_routes"]
    assert [r["provider"] for r in routes] == [
        "workbuddy-provider",
        "traework-provider",
    ]
    assert not re.search(
        r'"provider":\s*"workbuddy"', MANIFEST.read_text(encoding="utf-8")
    )
