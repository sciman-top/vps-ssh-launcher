# ChatGPT continuation capacity and header-wait heartbeat

## Incident evidence

All times below are Asia/Shanghai on 2026-12-05. Read-only inspection of the
Desktop transcript and BWG journal joined the following three independent
gpt-6.1-sol requests:

| Admission time | Result | Evidence |
| --- | --- | --- |
| 03:36:35 | completed | HTTP 200, successful=true, 43,460 input tokens |
| 03:36:49 | completed tool call | HTTP 200, successful=true, 43,661 input tokens, 43,264 cached |
| 03:37:04 | failed before text | HTTP 200 SSE response.failed, server_is_overloaded, nested Retry-After 365s |

The failed request waited 0ms in admission. This first rejection came from
upstream; subsequent model_cooldown refusals can be generated locally while
honoring that deadline. These facts do not identify the upstream's internal
capacity policy or quantify the probability added by CPA. A short input/tool
sequence also failed at 02:45, so large context is not a necessary condition.

The direct OAuth attempt at 03:08 produced commentary and a successful tool
result, then no continuation before interruption. No matching CPA request
appeared in that window. Its underlying error was not retained, so it cannot
be labeled a confirmed overload event.

Later retained failed request structures preserved full input history,
encrypted reasoning and matching counts of tool calls and outputs. This is
structural evidence only, not proof of semantic equivalence to direct OAuth.

## Reproduced gateway defect and change

Admission stopped its queue heartbeat after acquiring a slot. The relay
heartbeat started only after CPA returned HTTP headers. Uploading the request
and waiting for those headers therefore left an already-open SSE response
silent for up to the 300s upstream socket timeout.

The change runs the existing downstream-only heartbeat during that intervening
wait, stopping and joining it before starting the normal relay. It sends no
extra upstream request and changes no retry, model, credential or cooldown
policy. It improves slow-request liveness; it does not eliminate an explicit
upstream server_is_overloaded response or explain the direct OAuth failure.

Another observed limitation remains open: early committed SSE headers cannot
carry later upstream response headers. Production also leaves CPA's response
header passthrough disabled. No unverified metadata event or broad header
passthrough change is introduced by this patch.

The retry screenshot also has a configuration chronology explanation. Private
local config backups at 02:40 and 03:39 omit both retry fields on the active
`codex_local_access` provider, while the other provider has explicit zeroes.
The current config was modified at 03:44 and now sets both providers to 0/0.
Official current main defaults an unset stream retry budget to five, consistent
with the screenshot's 1/5. The installed session identifies itself as
0.173.0-alpha.4.1; its exact source was not obtained. Cockpit disabled automatic
application restart during switches, so file state does not establish hot
reload in an existing session. This patch does not rewrite the already-corrected
local config or restart Desktop.

## Verification and projection boundary

- New regression holds the mock upstream's headers until a downstream heartbeat
  arrives, then verifies a completed response and exactly one upstream call.
- The same regression against HEAD's old admission source fails; the candidate
  passes. Focused checks: 8 passed.
- Full gate: 1969 passed, 32 skipped, 918 subtests passed, exit 0. Skips cover
  unsupported Windows/POSIX features and opt-in real SSH integration.
- Initial full run had one integrity-pin mismatch because the pin was updated
  after that run began; the corrected pin check and subsequent full run pass.
- BWG dry-run: ADMISSION_IDLE_OK, ADMISSION_INTEGRITY_OK, DRY_RUN_OK,
  no_swap=true. It stages and validates candidate files without activation.

Candidate SHA-256:
`6f440c51b3a6b811b4a2f1b3a38cdc700f195e03e0e871a3b8e1f59fd720d71b`.
Expected production baseline:
`f9988abee01ac4cb69b5d212959756e46c6178850b96aff55f862385cfc69c29`.

Prepared local transaction:
`outputs/deploy-admission-header-heartbeat-20261205.ps1`.
Apply requires a clean committed source, verifies the baseline, acquires the
maintenance and exclusive request-drain locks, backs up admission, rendered
request guard and integrity pin, swaps those three files and restarts only
cpa-admission. Failure restores that backup and restarts admission again.
It does not restart Desktop or the CPA Docker container. Production activation
and natural Desktop acceptance are pending explicit approval for this remote
service change. No external model probe was sent for this patch.

## Public references

- [Official streaming response events](https://developers.openai.com/api/docs/guides/streaming-responses)
- [Official client overload parsing](https://github.com/openai/codex/blob/main/codex-rs/codex-api/src/sse/responses_error.rs)
- [Official client response header handling](https://github.com/openai/codex/blob/main/codex-rs/codex-api/src/sse/responses.rs)
- [Similar community report during active tasks](https://community.openai.com/t/codex-desktop-repeatedly-shows-selected-model-is-at-capacity-during-active-tasks/1387316)

Public main source and community reports establish possible protocol behavior
and comparable symptoms, not the exact installed client's implementation or
the cause of this incident.
