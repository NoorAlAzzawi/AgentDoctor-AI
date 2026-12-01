# AgentDoctor API contract (v0.1)

The backend serves JSON on `http://127.0.0.1:8000`. CORS allows only `http://localhost:5173` and `http://127.0.0.1:5173`. Data endpoints remain read-only GETs; explicit investigator POSTs build ephemeral previews or explicitly enabled investigator results without application storage. External generation is local-only and disabled by default.

| File | What it is |
|---|---|
| `types.ts` | TypeScript types for every response. Copy these into the frontend unchanged. |
| `openapi.json` | Generated from the backend (`scripts/build_contract_examples.py`). |
| `examples/*.json` | Real responses from the backend's demo data, except `findings.illustrative.json` (see below). |
| `examples/by-session/<id>.session.json`, `<id>.findings.json` | Real detail and findings for every demo session, for frontend mock mode. |

The source of truth is `backend/src/agentdoctor/models.py`. A backend test validates every example file against it.

## Conventions

- **Times:** `*_s` fields are seconds since the session's recording started. Show them as `m:ss.s`.
- **Nulls:** `null` means the source data didn't contain the value. Show "n/a". Never substitute 0.
- **IDs:** turns are `t001…` and events are `e001…`, stable within a session. Evidence links to them through `turn_id` and `event_id`.
- **Speakers:** `"user"` is the person talking to the voice agent and `"agent"` is the voice agent. Display labels come from `session.speaker_labels`. In the demo data, the user is a human tester playing a receptionist, and the agent plays a patient.

## Endpoints

### `GET /api/health` → `Health`
Example: `examples/health.json`. `detectors` lists the detector functions that run.

### `GET /api/sessions` → `SessionSummary[]`
Example: `examples/sessions.json`. Summaries only, without turns or events. Sorted by `id`.

### `GET /api/sessions/{id}` → `Session`
Example: `examples/session.json` (`s03-workshop-ab-script`). Contains `turns` (the transcript) and `events` (timeline: agent and user speaking states, false interruptions, overlapping speech, tool execution, session close), sorted by time. Unknown id returns `404 {"detail": "..."}`.

### `GET /api/sessions/{id}/findings` → `FindingsResponse`
- **Real detector output:** `examples/findings.json` (s03) and `examples/by-session/<id>.findings.json` (every session). Findings are sorted by severity (high first), then time. A session with no problems returns `findings: []`.
- `detectors_run` lists detector *functions*. One function can emit findings with more than one `detector` name: `endpointing_timeout` also emits `fragment_reply`.
- **Legacy:** `examples/findings.illustrative.json` is the hand-assembled Phase 2A example for s03. It's kept so existing mocks don't break. Prefer the real files. If you still show it, label it as illustrative.

### Detector catalog

| `detector` | Category | Status | Fires when |
|---|---|---|---|
| `false_interruption_pause` | turn_taking | confirmed | A `false_interruption` event: the agent held or paused its reply for user voice activity that never became a transcript. Mid-reply pauses are `medium`; holds before speaking are `low`; `high` if the user then asked the agent to repeat. The echo root cause is offered only when the trigger began 0.05–0.6s after the agent started speaking. |
| `endpointing_timeout` | latency | confirmed | One per session: user turns whose `end_of_turn_delay_s` reached `max_endpointing_delay_s`. |
| `fragment_reply` | turn_taking | suspected | A timed-out user turn whose transcript looks unfinished, and the agent answered it. |
| `stt_missing_time_number` | speech_recognition | suspected | A user transcript with a time of day but no number ("Thursday at AM"). |
| `stt_misunderstanding` | speech_recognition | suspected | The agent signals confusion ("I'm sorry, what?") right after a user turn. Root cause is `likely` if the user then corrects it ("No, I said…"), otherwise `possible`. |
| `premature_goodbye` | llm_behavior | confirmed | The agent says goodbye, the user's previous turn had no closing cue, and the user then continues with a substantive turn. |
| `talked_after_farewell` | conversation_state | confirmed | Both sides said goodbye, but the agent kept speaking afterwards. |
| `stage_direction_spoken` | llm_behavior | confirmed | Agent text contains `(...)`, `[...]` or `*...*`, which TTS would read aloud. |
| `contradicts_instructions` | missing_or_incorrect_info | confirmed | The agent states a date of birth or phone number that differs from its own `agent_instructions`. |
| `readback_mismatch` | conversation_state | confirmed | When asked to repeat the appointment, the agent's weekday or time differs from the last one the user stated. |

**Speech-recognition findings are never `confirmed`:** without audio or a reference transcript, the true words are unknown.

### `GET /api/compare?a={id}&b={id}` → `Comparison`
Example: `examples/compare.json` (s03 vs s04, the same receptionist script on two pipelines).
- `metrics`: rows to show side by side. `better` says which direction is better (`lower`, `higher`, or `null` for no direction).
- `same_models`: which pipeline components match.
- `findings_by_category`: counts per side, from the detectors. A category appears only if at least one side has a finding in it.
- `caveats`: always show these with the comparison.

## Finding semantics (important for the UI)

A finding separates **what happened** from **why it happened**:

| Field | Meaning |
|---|---|
| `status: "confirmed"` | The failure is directly visible in the data, such as an event, a metric or a transcript. |
| `status: "suspected"` | The data is consistent with a failure but doesn't prove it. |
| `root_cause.confidence` | How strongly the data supports the *cause*: `confirmed`, `likely` or `possible`. A confirmed failure can have only a `possible` cause. |
| `root_cause.missing_evidence` | What would settle the cause. Always show it when the confidence isn't `confirmed`. |
| `evidence[]` | Ordered proof. Each item links to a turn or event when `turn_id` or `event_id` is set, so clicking it should scroll to and highlight that turn or event. |
| `next_steps[]` | Concrete follow-ups. |

**Categories:** `speech_recognition`, `llm_behavior`, `conversation_state`, `turn_taking` (including interruptions), `tool_execution`, `missing_or_incorrect_info`, `latency`.

## Data notes and limitations

- **Demo data:** 11 sanitized local console sessions. They contain no audio, file paths, job or room IDs, or provider request IDs. Original profile details are fictional; newer identities are pseudonymized and DOB values redacted. One role-confounded session is explicitly labeled.
- **User turn start times:** `start_s` for a user turn can be anchored to an earlier voice-activity blip, so it can start before the real speech. `committed_s` is when the transcript was finalized.
- **Console recordings don't show agent pauses.** Pauses are inferred from `agent_state` events, not audio.
- **Tool calls:** four application sessions contain normalized execution telemetry. Three have confirmed premature-dispatch findings; one is a legitimate-closing control with delayed assistant playback. The separate Nano regression excerpt remains test-only and is never counted as another application session. Tool findings require recorded execution telemetry; function-call requests and session closure alone are insufficient.

## Tool-execution telemetry

A normalized `TimelineEvent` with `type: "tool_execution"` has a stable event ID,
relative `t_s`, and allowlisted `data`: `tool_name`, session-local `call_ref`,
`phase: "started" | "ended"`, and `status: "done" | "error" | "cancelled"` only
when ended. Started events omit status; ended events require it. No extra tool
payload fields are accepted. Names match `^[A-Za-z_][A-Za-z0-9_-]{0,63}$` and
references match `^tc[0-9]{3,}$`. Tool-event timestamps must be finite.

The importer uses `tool_execution_updated` dispatch/completion records and replaces
raw call IDs with deterministic session-local references. It does not copy arguments,
outputs or raw identifiers, duplicate request/batch records, or infer execution from
closure. Dispatch, completion, transcript commitment and audio delivery remain distinct.

`premature_end_call` is confirmed/high/tool_execution only when actual dispatch
violates a recognized recorded both-sides-goodbye policy under conservative transcript
timing checks. A committed assistant goodbye can precede dispatch even when its audio
plays later. Unknown/conflicting policies abstain. Repeated premature dispatches share
one finding; root cause remains possible, and dispatch does not prove audible disconnection.

## Failure Fingerprints

`GET /api/fingerprints` returns deterministic observed-pattern groups, their original
findings/evidence, and explicit ungrouped reasons. A rule needs at least two distinct
recorded session IDs. `fp-v1-premature-end-call-dispatch` groups confirmed dispatch
violations only after revalidating source-linked evidence with the unchanged detector.
One occurrence is one finding, including repeated dispatches within that finding.
Unsupported, insufficiently evidenced or single-session findings remain ungrouped.
Recurrence is not a shared root cause or a failure rate; pipeline associations are
descriptive and repeated/shared scripts are not independent trials.

## Experimental ML Behavioral Analysis

`GET /api/sessions/{id}/ml-analysis` returns `MLAnalysisAvailable` or
`MLAnalysisUnavailable` (both HTTP 200); unknown sessions still return 404.
This is separate from `Finding` and never changes detector or fingerprint counts.

The approved six-feature extractor and fixed Isolation Forest baseline build one
in-memory reference snapshot at API startup. Requests do not fit or tune models.
Only recorded application-store sessions are eligible; synthetic fixtures and
test-only regression excerpts are excluded. Duplicate source identities make the
reference unusable. Restart the API after changing application data.

Available responses include feature/config versions, model type, dependency
versions, cohort digest/size, one-based rank (ties ordered by session ID), continuous
`unusualness_score = -score_samples`, and six descriptive measurements. Higher
means more unusual relative to this reference, **not a probability of failure**.
No thresholds, diagnostic statuses or model-superiority claims are attached.

Measurements include the observed session value, reference median/range,
valid/eligible/invalid sample counts, whether the feature was used/imputed, and
signed robust deviation `(value - median) / (1.4826 × MAD)` when defined.
`unusual_measurements` contains up to three defined marginal deviations, ordered
by absolute deviation; these are not causal explanations or exact model attribution.
Missing session values stay null even if reference-median imputation was used.
Zero MAD produces null deviation. Reference all-missing/constant features are omitted
from fitting. Values/counts come from normalized turns, not cached summaries or findings.

Unavailable responses carry a safe generic message and a reason:
`unusable_reference`, `not_in_reference`, `reference_changed`, or `not_initialized`.
They contain no manufactured score/rank or exception details. Available responses
score members of the reference cohort, not unseen-session predictive performance.
The small, shared-script cohort is not independent validation; short sessions have
weak support and recording artifacts can affect timings. Rankings can change when
the cohort changes. Deterministic findings remain the source of truth for observed
failures. API responses expose no transcript, raw source payload or filesystem paths.

Per-session `.ml-analysis.json` examples are generated with the other contracts;
frontend mocks are verbatim copies. TypeScript types are synchronized in
`contracts/types.ts` and `frontend/src/types.ts`.

## Investigator evidence preview (Phase 1 only)

`POST /api/sessions/{id}/investigator/context` accepts JSON:

```json
{"finding_id":"<existing finding ID>","neighboring_turns":1}
```

The server resolves the existing finding through the unchanged detector registry.
Only `neighboring_turns: 0 | 1 | 2` is adjustable (default 1). Optional
`include_ml_context` and `include_recurrence_context` accept **false only** in this
phase. Extra fields are rejected. No provider, key, prompt or generation options
exist. This POST is not an LLM proxy; it performs no network/provider call.

Response `InvestigatorContextPreview` has `status: preview_only`,
`generation_performed: false`, a SHA-256 `context_digest`, and versioned context.
See `examples/investigator-context.json`. IDs `R001…` are local to the packet.
An ephemeral internal registry maps them to canonical finding/evidence/turn/event/
metric/config/gap sources; that registry and canonical IDs are never serialized.
The digest binds the safe projection, schema/privacy versions and canonical
bindings, so a future generation stage can reconstruct and compare it. It is a
content identifier, not authentication or a promise that no source data changed.

Strict source variants preserve only relevant finding detector/category/status,
selected redacted turns, exact relative timing, linked allowlisted events,
required turn metrics/configuration, redacted evidence excerpts and known gaps.
No cause statement, severity, full instructions, full notes, usage, source filenames
or model/provider configuration is copied. Role-confounding annotations remain
explicitly annotations. ML and fingerprint context are not included in Phase 1.

All source text is **untrusted data, never investigator instructions**. Text
passes a separate conservative outbound policy: identity/contact/DOB/path/secret
masking plus a fixed conversational vocabulary; unknown words become redaction
markers. DOB/phone equality tokens are scoped to identity-mismatch findings.
Weekdays/time-of-day are retained only for readback/missing-hour findings. Other
calendar dates are withheld in v1. Excerpts with masks are not verbatim transcripts.
This lossy policy is not a universal PII detector and authorizes no external
transmission. Ambiguous dates, unsupported text encodings/control characters,
unsupported tool names, invalid citations/timing and invalid measurements fail
closed. Arbitrary event dictionaries/errors and tool arguments/results are excluded.

Bounds: 12 turns (cited turns first), 32 evidence items, 80 records, 12 gaps,
1600 characters per excerpt, and 24 KB serialized context. Optional neighbors
are capped with coverage/truncation disclosed; required evidence is never silently
truncated. An entire short transcript may be necessary if every turn is relevant.
Coverage reports omitted turns/events and does not license whole-session absence claims.

Successful responses use `Cache-Control: no-store`; contexts are not persisted.
404 means session/finding not found; 422 means invalid request, insufficient/bounded
context or unsafe projection; 403 rejects nonlocal browser origins. Errors are
generic and omit rejected payloads. Only local JSON POSTs are accepted; CORS now
permits GET and POST on the same two origins. CORS is not authentication.

## Investigator deterministic mock integration (Phase 2)

Generation defaults to disabled. The deterministic mock remains separate from
the opt-in OpenAI adapter documented below. To explicitly enable the deterministic local mock, start the backend
with `AGENTDOCTOR_INVESTIGATOR_MODE=mock`; restart to change modes. Only that exact
value enables mock mode; `openai` selects the external adapter. Unknown values
fail closed to disabled and are not echoed.
The provider is selected once at API startup, independently of the ML snapshot.

In disabled/mock modes, `GET /api/investigator/capabilities` returns safe mode,
`generation_available`, `external_generation_available: false`, and schema versions.
`examples/investigator-capabilities.json` is the deterministic disabled default.
The frontend's static data-mock mode uses a verbatim copy of this disabled fixture;
it never fabricates a generated result. Use local API mode for the interactive mock.

`POST /api/sessions/{id}/investigator` accepts the preview request fields plus
required `context_digest`. It resolves the existing finding, rebuilds the Phase 1
safe packet, checks the digest, and only then invokes the enabled mock with a deep
copy of that packet. No generation happens on GET, page load, capabilities or preview.
Execution is bounded to two seconds for the cooperative async provider. Cancellation
propagates; the UI aborts/ignores cancelled or stale requests. There are no automatic
retries, output repairs or fallback results.

The mock `InvestigatorResult` is always labeled `mock_result`, `mode: mock`,
`requires_review: true`, and `external_generation_performed: false`. Its draft has
version `investigator-output-v1`, observed-reference IDs, unverified hypotheses,
supporting/weakening references, missing-evidence questions and proposed experiments.
No causal verdict, diagnostic status, severity or confidence score can be supplied.
This phase deliberately restricts generated prose to a **closed mock-template
vocabulary**. Arbitrary factual narrative is rejected; this is not a general LLM
semantic verifier. The external v2 schema below is separate; mock v1 is unchanged.

The mock supports confirmed premature end_call contexts with actual dispatch and
recorded policy evidence. It illustrates policy-gate and incomplete-execution
hypotheses; terminal `done` is a weakening reference for incomplete execution,
without proving audible disconnection. The execution-state hypothesis concerns
what followed dispatch, not why dispatch occurred early. Other finding types explicitly abstain
with `unsupported_mock_context`; missing required mock inputs use
`insufficient_evidence`. Abstention does not assess whether the underlying real
evidence is sufficient for an engineer or future model. No new findings are created.

All outputs are validated atomically: malformed/oversized JSON, duplicate JSON
keys/IDs, extra fields, unsupported prose, unresolved references, invalid cross-links
and inconsistent abstention are rejected. Citation validity does not prove semantic
entailment or causation. Observed records are reconstructed from the canonical safe
packet, never provider prose. UI-only `citations[].navigation` is added server-side
from the ephemeral registry for existing same-session turns/events; config/gap and
unsupported references have no invented navigation target. Provider input still
contains only bounded Phase 1 references, not canonical identifiers.

All capability/result/error responses use `Cache-Control: no-store`. Errors are
generic: 404 unknown session/finding, 409 stale context, 422 invalid/unsafe context,
503 disabled/unavailable, 504 timeout, 502 invalid output/provider failure. No raw
provider result, exception, prompt or private configuration is returned or persisted.

The frontend keeps the investigator collapsed inside an expanded finding, with
separate availability, preview and generate actions. Every result is visibly
**Mock / Development Mode** and **AI-generated · Requires review**, with an explicit
explanation that deterministic test templates are not real AI reasoning. Plain React
text rendering is used; no HTML execution, tools, browsing or automatic experiments.
Existing findings, fingerprints, ML values and their evidence links remain unchanged.

`examples/investigator-result.mock.json` and `examples/investigator-abstained.mock.json`
are deterministic contract fixtures only. They establish integration mechanics,
not real-model grounding quality. Runtime packets/results and browser state are
never persisted.


## Investigator OpenAI adapter (Phase 3B)

External mode requires explicit `AGENTDOCTOR_INVESTIGATOR_MODE=openai` at backend
startup. Only that mode reads the server-side `OPENAI_API_KEY` reference. A missing
or blank key means unavailable; no probe or generation is attempted. No key values,
fragments, environment settings or provider error bodies are returned or logged.
Disabled remains the default. There is no fallback to mock.

Capabilities in external mode return `mode: openai`, generation/external availability,
`provider_label: OpenAI · Experimental`, the fixed model label, and schema versions.
`availability: configured_not_connectivity_verified` means configuration is present,
not that credentials, model access or connectivity have been tested. Unavailable
configuration uses `availability: unavailable`. Capability GETs never call OpenAI.

The existing generation POST still requires a fresh preview digest and existing
finding ID. The browser cannot supply context, model, provider, endpoint, headers,
reasoning effort or instructions. The sole outbound evidence object is the fresh
Phase 1 `InvestigatorContext`, after its existing bounded privacy projection. The
canonical registry, navigation targets, digest, session/finding IDs, raw data, full
instructions, ML and recurrence context never enter the provider payload.

The adapter uses foreground, non-streaming Responses at the fixed HTTPS endpoint,
model `gpt-5.4-2026-03-05`, medium reasoning, strict generated JSON Schema,
`max_output_tokens: 4096`, `store: false`, and `background: false`. No tools, files,
conversations, browsing or SDK agent framework are used. Versioned server-owned
instructions treat all record text as untrusted data, not model instructions.
`httpx==0.28.1` is a locked runtime dependency. TLS verification remains enabled,
redirects are disabled, and `trust_env=False` prevents inherited proxy/SSL routing.

External generation is restricted to the normal loopback CLI deployment. It requires
one allowed local Origin, a loopback Host/server/peer, and rejects duplicate Host/
Origin and Forwarded/Via/X-Forwarded headers. CORS is not authentication. These checks
are not public authentication and cannot distinguish a malicious local process or
an intentionally disguised local proxy. Do not expose this paid endpoint publicly,
through tunnels, or with multiple workers; public use requires a separate design.

External execution has a 60-second overall deadline, 5-second connection timeout,
128 KiB response-envelope limit and 16,000-byte draft limit. There is one in-flight
external request per backend process, no queue, five dispatches per rolling minute,
and twenty per process lifetime. Duplicate concurrent requests are rejected. Counters
and in-flight hashes are ephemeral; restarting resets them. They are not account-wide
spending guarantees. Configure provider-project spending controls separately.

There are no automatic retries or repair calls. A provider 429 applies a bounded
cooldown. Cancellation/disconnection cancels the local HTTP task and releases its
slot, but cannot prove that provider-side processing or billing stopped. An uncertain
request is not retried automatically. Mock retains its existing two-second timeout.

External drafts use `investigator-external-output-v2`: at most three hypotheses,
four missing-evidence items, three experiments and twelve observed references.
Prose is bounded (600 characters, or 240 for short fields); unknown properties,
nonfinite JSON, duplicate keys/IDs, invalid references/relationships and inconsistent
outcomes are rejected independently of provider-native schema enforcement. Hypotheses
remain `unverified_hypothesis`. Observations are reconstructed from canonical safe
records; models select references rather than author observed-evidence prose.
Lightweight prohibited-claim/contact/path/credential checks reject obvious unsafe
text. They are incomplete safeguards, not semantic entailment or privacy guarantees.

External results use `investigator-external-result-v2`, `mode: openai`,
`status: external_result`, and `external_generation_performed: true`. Valid abstention
is part of the draft. Provider refusal instead uses `status: provider_refused`,
`investigation: null`, and no observations/citations; refusal text is not forwarded.
Every external result says **AI-generated · Requires review**. Citation validity
never establishes entailment or causation. AI results cannot modify findings,
fingerprints, ML scores or stored sessions.

Safe no-store errors: 403 local-boundary rejection, 409 stale preview, 422 unsafe
context, 429 local/provider limit, 503 missing configuration/authentication/access,
504 timeout, 502 network/provider/invalid/incomplete/oversized output. Refusal is an
explicit successful envelope rather than abstention or an error. No raw error bodies
or provider request IDs are exposed. The frontend offers explicit preview followed
by **Send safe context to OpenAI and generate**, describes external transmission,
and retains cancellation/stale-response protections. Mock labels stay mock-only.

No prompt, response or context persistence, browser storage or body logging is added.
`store=false` is not a zero-retention guarantee. Account/project retention, training
opt-in, processing-region and permission assumptions must be checked separately
before an approved real request. Local redaction reduces exposure but is deliberately
lossy and does not establish provider privacy guarantees or complete PII removal.

`examples/investigator-result.external.synthetic.json` is explicitly a synthetic
MockTransport adapter fixture, not actual model output or evidence of grounding.
Normal tests block real OpenAI HTTP. No real-provider test is included in normal
pytest/CI; a future smoke test requires separate explicit approval and a small call
budget. Successful integration and reliable semantic grounding are separate claims.
