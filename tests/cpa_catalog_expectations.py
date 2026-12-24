"""Shared catalog literals for tests that pin the CPA route contract.

These are deliberately independent copies of the expected catalog: deriving
them at assert time from scripts/remote/cpa_provider_routes.json (the source
of truth they check) would make the checks circular. A catalog change updates
this file once, the manifest, and the guardrails oracle -- see
docs/runbooks/cpa-catalog-change-checklist.md -- instead of a dozen fixture
literals.
"""

# ChatGPT Plus OAuth lane aliases in route-manifest order. gpt-6.1-terra
# adopted 2026-10-27 (user directive; morning-same-day tombstone reversed).
# gpt-reserve retired 2026-11-04 (user directive): the OAuth route and the
# gpt-5.6-luna rename are gone, while the bare name stays in
# codex_api_key_exclusions as a tombstone so API-key channels cannot claim it.
# Tombstoned in oauth_exclusions too on 2026-11-14 (user directive: never
# use): the upstream codex catalog re-advertised gpt-6-sol / gpt-reserve /
# codex-auto-review after the 2026-11-13 drop; all three stay undeclared and
# double-tombstoned so neither OAuth nor Codex API-key lanes can ever claim
# them.
# gpt-6.1-sol / gpt-6.1-terra retired 2026-11-13 after the upstream catalog
# dropped both names (400 model_not_found); restored 2026-11-14 (user
# directive) after a GET /backend-api/codex/models probe served both slugs
# again. gpt-6.1-terra retired on user directive on 2026-11-26 and re-opened
# on user directive on 2026-12-07.
# Catalog retirement now requires an explicit user directive
# (docs/runbooks/cpa-catalog-change-checklist.md 前置铁律).
OAUTH_ROUTE_ALIASES = [
    "gpt-6-luna",
    "gpt-6.1-sol",
    "gpt-6.1-terra",
    "gpt-6.2-sol",
    "gpt-6.3-astra",
]

# Antigravity (Google AI Pro) OAuth lane aliases in route-manifest order.
# Declared 2026-10-14 and initially restricted to gemini-3.8-flash-high;
# widened 2026-11-16/11-18/11-19 with the gemini-4 family and claude pair by
# user directive. All three gemini-4 models retired 2026-11-24 (user
# directive, after the fourth credential-level TOS_VIOLATION sweep hit
# jalumuruvenkatarao and every G4-capable account left the pool); the same
# day the user re-opened gemini-3.8-flash-high (the lane's only flash tier)
# to keep the three flash-only free credentials in service. The gemini-4
# names stay tombstoned in antigravity_oauth_exclusions so neither OAuth nor
# Codex API-key lanes can re-register them. Gated by antigravity-oauth
# admission: cpa_policy.py rejects a shared subscription OAuth route missing
# its reviewed lane.
ANTIGRAVITY_OAUTH_ROUTE_ALIASES: list[str] = []

# Antigravity-exposed models retired from the lane on 2026-10-14, plus
# claude-haiku-5-5 tombstoned 2026-10-16: the bare name is a Claude-family name
# the antigravity catalog may carry, so the antigravity lane must never
# auto-register it. The name is claimed by the claude-oauth subscription
# lane (2026-10-17) — the exclusion is what
# keeps the antigravity OAuth credential from claiming the same alias. The
# 2026-10-14 set stays in the manifest exclusion list (and in
# codex_api_key_exclusions) as tombstones so neither OAuth nor Codex API-key
# lanes can re-register them. Three more tombstones added 2026-10-17
# (claude-opus-5-5-high, claude-sonnet-5-5-high, gemini-4-argon-high) —
# kept in manifest order; the manifest remains the enforced source of truth.
# claude-opus-5-5-high left the exclusion list 2026-11-18 (user directive):
# it is now a declared antigravity route model, still tombstoned in
# codex_api_key_exclusions so the API-key lane cannot claim it.
# claude-sonnet-5-5-high left the exclusion list 2026-11-16 (user decision):
# it is now a declared antigravity route model, still tombstoned in
# codex_api_key_exclusions so the API-key lane can never claim it.
# gemini-3.8-flash-high rejoined the exclusion list 2026-11-24 (fourth-TOS
# retirement batch) and LEFT it the same day (user directive re-opening the
# flash tier on the three flash-only free credentials). The gemini-4 names
# stay tombstoned (retired with their G4-capable accounts).
ANTIGRAVITY_OAUTH_EXCLUSIONS = [
    "gemini-3-flash",
    "gemini-3.1-flash-image",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash-high",
    "gemini-3.8-flash-tiered",
    "gemini-4-argon-high",
    "gemini-4-neon-xhigh",
    "claude-haiku-5-5",
    "claude-opus-4-6-thinking",
    "claude-opus-5-5-high",
    "claude-sonnet-4-6",
    "claude-sonnet-5-5-high",
    "gpt-oss-120b-medium",
    "gemini-4-carbon-high",
    "gemini-4-hydrogen-xhigh",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash-thinking",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-low",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-sonar",
    "gemini-4-hydrogen-tiered-high",
    "gemini-4-hydrogen-tiered-xhigh",
    "tab_flash_lite_preview",
    "tab_jump_flash_lite_preview",
]

# Claude (Anthropic Pro) OAuth lane aliases: declared 2026-10-17, retired
# 2026-10-20 when Anthropic suspended the account (account_on_hold); the
# credential was removed by the operator and the route left the manifest.
# Kept as an empty tombstone so a resurrection without a reviewed re-attach
# transaction fails the catalog and doctor gates.
CLAUDE_OAUTH_ROUTE_ALIASES: list[str] = []

# Every OAuth alias across the routes, manifest order.
ALL_OAUTH_ROUTE_ALIASES = (
    OAUTH_ROUTE_ALIASES + ANTIGRAVITY_OAUTH_ROUTE_ALIASES + CLAUDE_OAUTH_ROUTE_ALIASES
)

# Admission lane models exactly as frozen in scripts/remote/cpa-admission.json.
# deepseek-official retired 2026-10-11 with the api.deepseek.com channel.
# claude-oauth retired 2026-10-20 (see above).
ADMISSION_LANE_MODELS = {
    "workbuddy-oauth": [
        "deepseek-v4.1-flash-wb",
        "glm-5.3-flash-wb",
        "kimi-k3.2-flash-wb",
        "minimax-m3.1-flash-wb",
    ],
    "chatgpt-oauth": list(OAUTH_ROUTE_ALIASES),
    "zhipu-coding-plan": ["glm-5.3-flash"],
    "zcode-start-plan": [],
    "antigravity-oauth": list(ANTIGRAVITY_OAUTH_ROUTE_ALIASES),
    "traework-oauth": [
        "deepseek-v4.1-flash-trae",
        "glm-5.3-flash-trae",
        "kimi-k3.2-flash-trae",
        "minimax-m3.1-flash-trae",
    ],
}

# WorkBuddy plugin pins are realm-specific. Keep this independent from the
# route manifest so a CN/INTL swap is caught instead of silently accepted by
# the catalog union check.
WORKBUDDY_PLUGIN_MODELS = {
    # 2026-11-26: workbuddy-ai-provider (INTL) is formally uninstalled/retired;
    # only workbuddy-provider (CN) remains active. 2026-11-28 (user
    # directive): the hy4 flash tier opened as the x0.00 promo pin
    # hy4flash-free and moved to its paid sibling hy4flash (x0.03) the same
    # day, ahead of the promo's 2026-11-30 expiry. 2026-12-22 (user
    # directive): hy4flash and mimo-v2.6-pro retired to tombstones, the
    # deepseek-v4.1-flash external name renamed to deepseek-v4.1-flash-wb,
    # and minimax-m3.1-flash-wb opened; the INTL retirement stays untouched.
    # 2026-12-24 (user directive): kimi-k3.2-flash opened as a CN pin with
    # the non-fork -wb client alias; the wb-side tombstone held since
    # 2026-12-22 is lifted.
    "cn": [
        "deepseek-v4.1-flash",
        "glm-5.3-flash",
        "kimi-k3.2-flash",
        "minimax-m3.1-flash",
    ],
}
WORKBUDDY_PLUGIN_ADMISSION_MODELS = {
    "cn": [
        "deepseek-v4.1-flash-wb",
        "glm-5.3-flash-wb",
        "kimi-k3.2-flash-wb",
        "minimax-m3.1-flash-wb",
    ],
}

# Every model cpa-admission must register across the shared-account lanes.
ADMISSION_MODEL_LANES = frozenset().union(*ADMISSION_LANE_MODELS.values())

# Provider aliases in the order cpa-health builds a generation-all matrix
# after the OAuth block: slot-1 channel aliases, the scheduled-gate baseline,
# then remaining provider aliases in manifest order.
PROVIDER_MATRIX_TAIL = [
    # gpt-6.2-astra promoted to active 2026-11-18 (user directive);
    # gpt-6-astra and gpt-5.6-terra retired 2026-11-18; gpt-6-astra
    # re-opened on slot-1 2026-11-30 (user directive).
    "gpt-6.2-astra",
    "gpt-6-astra",
    # gpt-6.1-sol-input retired 2026-11-11 (user directive). The bare name
    # stays in oauth_exclusions and codex_api_key_exclusions as a tombstone,
    # so an accidental re-registration fails the readiness catalog gate.
    "glm-5.3-flash",
    # Slot-2 OpenCode retired 2026-11-20 (user cancelled the OpenCode Go
    # subscription and directed the slot closed; same auth-class 403 poison
    # risk as the 2026-11-11 lapse). deepseek-v4.1-flash-oc /
    # glm-5.3-oc / glm-5.3-flash-oc stay in oauth_exclusions as tombstones.
    # The bare deepseek-v4.1-flash name stays OUT of the provider matrix:
    # it rides the workbuddy plugin lane (shared-subscription policy,
    # matrix probes forbidden; cpa-health.py skips it explicitly).
    # glm-5.4 retired 2026-12-08 (user directive).
    # codex_api_key_routes follow the provider block in the matrix order.
    # muse-spark-1.3-contributor retired 2026-10-18 with the slot-2 channel
    # (user decision). deepseek-v4.1-flash moved the same day to the
    # workbuddy plugin credential — a shared-subscription-style lane that is
    # not matrix-probed (same policy as the claude/antigravity OAuth lanes).
    # claude_api_key_routes retired 2026-10-17 (zen claude route); the Claude
    # subscription OAuth lane models are not matrix-probed (no scheduled
    # generation probes on shared-subscription lanes).
]
