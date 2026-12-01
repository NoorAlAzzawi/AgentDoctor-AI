// AgentDoctor API types. Mirrors backend/src/agentdoctor/models.py (the source of truth).
// All `*_s` fields are seconds relative to the session's recording start.
// `null` means the source report did not contain the value. Never fill it in.

export type Speaker = "user" | "agent";

export type Category =
  | "speech_recognition"
  | "llm_behavior"
  | "conversation_state"
  | "turn_taking"
  | "tool_execution"
  | "missing_or_incorrect_info"
  | "latency";

export type Severity = "high" | "medium" | "low";
/** Is the failure itself directly observed in the data ("confirmed"), or only suspected? */
export type FindingStatus = "confirmed" | "suspected";
/** How well the data supports the stated root cause. */
export type RootCauseConfidence = "confirmed" | "likely" | "possible";

export type EventType =
  | "agent_state"
  | "user_state"
  | "false_interruption"
  | "overlapping_speech"
  | "session_close"
  | "tool_execution";

// ---------- sessions ----------

export interface Models {
  stt: string | null;
  llm: string | null;
  tts: string | null;
  turn_detector: string | null;
  interruption_detector: string | null;
}

export interface LatencyStats {
  n: number;
  median_s: number | null;
  p90_s: number | null; // nearest-rank p90
}

export interface SessionStats {
  duration_s: number | null;
  user_turns: number;
  agent_turns: number;
  e2e_latency: LatencyStats;
  llm_ttft: LatencyStats;
  tts_ttfb: LatencyStats;
  end_of_turn_delay: LatencyStats;
  endpointing_timeouts: number;
  false_interruptions: number;
  interrupted_agent_turns: number;
  overlapping_speech_events: number;
}

export interface SessionSummary {
  id: string;
  title: string;
  notes: string | null;
  pipeline_label: string | null; // "workshop" | "recommended" | "hybrid" | "nano" | null
  models: Models;
  synthetic: boolean;
  stats: SessionStats;
}

export interface SourceInfo {
  format: "livekit_session_report";
  sdk_version: string | null;
  original_name: string;
  imported_at: string; // ISO 8601
  synthetic: boolean;
}

export interface SessionConfig {
  allow_interruptions: boolean | null;
  min_interruption_duration_s: number | null;
  min_endpointing_delay_s: number | null;
  max_endpointing_delay_s: number | null;
  preemptive_generation: boolean | null;
}

export interface TurnMetrics {
  e2e_latency_s: number | null; // agent turns
  end_of_turn_delay_s: number | null; // user turns
  transcription_delay_s: number | null; // user turns
  llm_ttft_s: number | null; // agent turns
  tts_ttfb_s: number | null; // agent turns
  playback_latency_s: number | null; // agent turns
}

export interface Turn {
  id: string; // "t007"
  index: number;
  speaker: Speaker;
  text: string;
  start_s: number | null; // user turns: may be anchored to an earlier voice-activity blip
  end_s: number | null;
  committed_s: number | null; // agent: reply created (before audio); user: after final transcript
  interrupted: boolean;
  transcript_confidence: number | null; // user turns only
  metrics: TurnMetrics;
}

/** Allowlisted lifecycle data. tool_name matches ^[A-Za-z_][A-Za-z0-9_-]{0,63}$;
 * call_ref matches ^tc[0-9]{3,}$ and is local to a session, never a raw ID.
 * Started events omit status; ended events require a terminal status. */
export type ToolExecutionData = {
  tool_name: string;
  call_ref: string;
} & (
  | { phase: "started"; status?: never }
  | { phase: "ended"; status: "done" | "error" | "cancelled" }
);

export interface TimelineEvent {
  id: string; // "e042"
  t_s: number;
  type: EventType;
  // agent_state / user_state: { from: string; to: string }
  // false_interruption:       { resumed: boolean }
  // overlapping_speech:       { is_interruption: boolean; probability: number | null; detection_delay_s: number | null }
  // session_close:            { reason: string; error: string | null }
  // tool_execution:           ToolExecutionData (validated by the backend)
  data: Record<string, unknown>;
}

export interface Session extends SessionSummary {
  source: SourceInfo;
  config: SessionConfig;
  speaker_labels: Record<Speaker, string>;
  agent_instructions: string | null;
  turns: Turn[];
  events: TimelineEvent[];
  usage: Record<string, unknown>[];
}

// ---------- findings ----------

export interface Evidence {
  kind: "transcript" | "metric" | "event" | "config";
  label: string;
  value: string;
  turn_id: string | null; // link to Turn.id
  event_id: string | null; // link to TimelineEvent.id
  t_s: number | null;
}

export interface RootCause {
  statement: string;
  confidence: RootCauseConfidence;
  missing_evidence: string[];
}

export interface Finding {
  id: string;
  session_id: string;
  detector: string;
  title: string;
  summary: string;
  category: Category;
  severity: Severity;
  status: FindingStatus;
  time_range: { start_s: number; end_s: number } | null;
  turn_ids: string[];
  evidence: Evidence[];
  root_cause: RootCause;
  next_steps: string[];
}

export interface FindingsResponse {
  session_id: string;
  detectors_run: string[];
  findings: Finding[];
}

// ---------- comparison ----------

export interface ComparedMetric {
  key: string;
  label: string;
  unit: "s" | "count";
  a: number | null;
  b: number | null;
  better: "lower" | "higher" | null; // null: no "better" direction
}

export interface Comparison {
  a: SessionSummary;
  b: SessionSummary;
  same_models: Record<"stt" | "llm" | "tts", boolean>;
  metrics: ComparedMetric[];
  findings_by_category: Record<string, { a: number; b: number }>;
  caveats: string[];
}

export interface Health {
  status: "ok";
  version: string;
  detectors: string[];
}

// ---------- recurring observed patterns ----------

export interface FingerprintOccurrence {
  session_id: string;
  session_title: string;
  session_notes: string | null;
  pipeline_label: string | null;
  models: Models;
  config: SessionConfig;
  finding_id: string;
  title: string;
  severity: Severity;
  status: FindingStatus;
  time_range: { start_s: number; end_s: number } | null;
  evidence: Evidence[];
}

export interface FailureFingerprint {
  id: string;
  name: string;
  detector: string;
  category: Category;
  characteristics: string[];
  occurrence_count: number;
  affected_session_count: number;
  session_ids: string[];
  pipelines: (string | null)[];
  severity_counts: Record<Severity, number>;
  status_counts: Record<FindingStatus, number>;
  occurrences: FingerprintOccurrence[];
  caveat: string;
}

export interface UngroupedFinding {
  session_id: string;
  session_title: string;
  finding_id: string;
  detector: string;
  category: Category;
  severity: Severity;
  status: FindingStatus;
  reason: "no_rule" | "insufficient_evidence" | "single_session";
  explanation: string;
}

export interface FingerprintsResponse {
  rule_version: "1";
  recorded_session_count: number;
  finding_count: number;
  grouped_finding_count: number;
  excluded_synthetic_session_count: number;
  fingerprints: FailureFingerprint[];
  ungrouped: UngroupedFinding[];
  caveats: string[];
}

// Experimental telemetry analysis. Never a diagnostic Finding.
export type MLFeatureName =
  | "response_latency_median_s" | "llm_ttft_median_s" | "tts_ttfb_median_s"
  | "playback_latency_median_s" | "transcription_delay_median_s"
  | "interrupted_agent_turn_share";

export interface MLMeasurement {
  feature: MLFeatureName;
  unit: "s" | "fraction";
  value: number | null;
  reference_median: number | null;
  reference_minimum: number | null;
  reference_maximum: number | null;
  robust_deviation: number | null;
  valid_sample_count: number;
  eligible_sample_count: number;
  invalid_sample_count: number;
  used_by_model: boolean;
  imputed_for_model: boolean;
}

export interface MLAnalysisAvailable {
  status: "available";
  session_id: string;
  experimental: true;
  feature_schema_version: string;
  config_version: string;
  model_type: "IsolationForest";
  unusualness_score: number;
  reference_rank: number;
  reference_size: number;
  reference_digest: string;
  scoring_context: "reference_cohort";
  dependency_versions: Record<string, string>;
  measurements: MLMeasurement[];
  unusual_measurements: MLMeasurement[];
  caveats: string[];
}

export interface MLAnalysisUnavailable {
  status: "unavailable";
  session_id: string;
  experimental: true;
  reason: "unusable_reference" | "not_in_reference" | "reference_changed" | "not_initialized";
  message: string;
  caveats: string[];
}
export type MLAnalysis = MLAnalysisAvailable | MLAnalysisUnavailable;

// Investigator Phase 1: bounded context preview only, no generated investigation.
export type InvestigatorRef = string; // ^R[0-9]{3}$, request-local
export type InvestigatorDetector =
  | "false_interruption_pause" | "endpointing_timeout" | "fragment_reply"
  | "stt_missing_time_number" | "stt_misunderstanding" | "premature_goodbye"
  | "premature_end_call" | "talked_after_farewell" | "stage_direction_spoken"
  | "contradicts_instructions" | "readback_mismatch";
export type InvestigatorLimitation =
  | "preview_only_no_generation" | "session_text_is_untrusted_data"
  | "transcript_not_audio" | "partial_context" | "redacted_text_not_verbatim"
  | "timing_semantics_differ" | "role_confounded" | "synthetic_validation_data"
  | "context_does_not_establish_root_cause";
export interface InvestigatorPreviewRequest {
  finding_id: string;
  neighboring_turns?: 0 | 1 | 2;
  include_ml_context?: false;
  include_recurrence_context?: false;
}
interface InvestigatorRecordBase {
  ref: InvestigatorRef;
  trust: "untrusted_session_data";
}
export type InvestigatorSourceRecord = InvestigatorRecordBase & (
  | {kind: "finding"; detector: InvestigatorDetector; category: Category; status: FindingStatus}
  | {kind: "transcript"; role: Speaker; text: string; redacted: boolean;
      start_s: number | null; end_s: number | null; committed_s: number | null; interrupted: boolean}
  | {kind: "agent_state" | "user_state"; t_s: number;
      data: {from: InvestigatorState | null; to: InvestigatorState | null}}
  | {kind: "false_interruption"; t_s: number; data: {resumed: boolean | null}}
  | {kind: "overlapping_speech"; t_s: number;
      data: {is_interruption: boolean | null; probability: number | null; detection_delay_s: number | null}}
  | {kind: "session_close"; t_s: number;
      data: {reason: "user_initiated" | "participant_disconnected" | "job_shutdown" | "error" | "unknown"}}
  | {kind: "tool_execution"; t_s: number; data: ToolExecutionData}
  | {kind: "metric"; turn_ref: InvestigatorRef;
      name: keyof TurnMetrics | "transcript_confidence"; value: number; unit: "s" | "reported_score"}
  | {kind: "config"; key: keyof SessionConfig; value: boolean | number | null}
  | {kind: "evidence"; evidence_kind: Evidence["kind"]; excerpt: string; redacted: boolean;
      turn_ref: InvestigatorRef | null; event_ref: InvestigatorRef | null; t_s: number | null;
      time_basis: "speech_start" | "speech_end" | "commit" | "event" | "unspecified"}
  | {kind: "annotation"; code: "role_confounded"; origin: "dataset_annotation"}
);
export type InvestigatorState = "initializing" | "listening" | "speaking" | "thinking" | "away" | "idle";
export interface InvestigatorContext {
  schema_version: "investigator-context-v1";
  privacy_policy_version: "outbound-v1";
  case_ref: "case001";
  finding_ref: InvestigatorRef;
  evidence_refs: InvestigatorRef[];
  records: InvestigatorSourceRecord[];
  known_gaps: {ref: InvestigatorRef; description: string; redacted: boolean; origin: "detector_missing_evidence"}[];
  coverage: {transcript_scope: "selected_turns"; total_turn_count: number; included_turn_count: number;
    omitted_turn_count: number; omitted_event_count: number; neighboring_turns: 0 | 1 | 2; truncated: boolean};
  limitation_codes: InvestigatorLimitation[];
}
export interface InvestigatorContextPreview {
  status: "preview_only";
  context_digest: string;
  context: InvestigatorContext;
  generation_performed: false;
}

// Phase 2 uses deterministic mock templates only. These literals deliberately
// reject arbitrary factual narrative; they do not validate real-model reasoning.
export interface InvestigatorGenerationRequest extends InvestigatorPreviewRequest {
  context_digest: string;
}
export interface InvestigatorMockCapabilities {
  mode: "disabled" | "mock";
  generation_available: boolean;
  external_generation_available: false;
  context_schema_version: "investigator-context-v1";
  output_schema_version: "investigator-output-v1";
}
export interface InvestigatorHypothesis {
  id: string;
  statement: "The closing-policy gate may not have been enforced before dispatch." |
    "Tool execution may have remained incomplete after dispatch.";
  epistemic_status: "unverified_hypothesis";
  supporting_refs: InvestigatorRef[];
  weakening_refs: InvestigatorRef[];
  missing_evidence_ids: string[];
}
export interface InvestigatorDraft {
  schema_version: "investigator-output-v1";
  outcome: "hypotheses" | "abstained";
  abstention_reason: "insufficient_evidence" | "unsupported_mock_context" | null;
  observed_evidence_refs: InvestigatorRef[];
  hypotheses: InvestigatorHypothesis[];
  missing_evidence: {
    id: string;
    question: "What do independent policy-state, tool-execution and audio/playout traces show at the cited times?";
    hypothesis_ids: string[];
    motivating_refs: InvestigatorRef[];
  }[];
  experiments: {
    id: string;
    hypothesis_ids: string[];
    action: "Repeat the scenario with an explicit closing-policy gate, changing only that gate and collecting independent timing traces.";
    measurements_to_collect: ("policy state at dispatch" | "tool dispatch and terminal status" | "transcript commitment and audio/playout timing")[];
    outcome_supporting_hypothesis: "If policy enforcement changes the behavior while execution completes, that would support investigating the policy gate rather than incomplete execution; it would not prove causation.";
    outcome_weakening_hypothesis: "If independent traces show complete execution, that would weaken incomplete execution as an explanation; completion alone would not establish audible disconnection timing.";
    motivating_refs: InvestigatorRef[];
  }[];
}
export interface InvestigatorCitation {
  ref: InvestigatorRef;
  record: InvestigatorSourceRecord | InvestigatorContext["known_gaps"][number];
  navigation: {turn_id: string | null; event_id: string | null} | null;
}
export interface InvestigatorMockResult {
  status: "mock_result";
  schema_version: "investigator-result-v1";
  mode: "mock";
  provider_label: "Deterministic mock / test output — no LLM called";
  requires_review: true;
  external_generation_performed: false;
  validation: "schema_and_references_checked_not_semantic_verification";
  context_digest: string;
  investigation: InvestigatorDraft;
  observed_evidence: InvestigatorSourceRecord[];
  citations: InvestigatorCitation[];
  context_limitations: InvestigatorLimitation[];
  limitations: string[];
}

// External mode has bounded prose and a separate version; mock v1 stays closed.
export interface InvestigatorExternalCapabilities {
  mode: "openai";
  generation_available: boolean;
  external_generation_available: boolean;
  provider_label: "OpenAI · Experimental";
  model_label: "gpt-5.4-2026-03-05";
  availability: "configured_not_connectivity_verified" | "unavailable";
  context_schema_version: "investigator-context-v1";
  output_schema_version: "investigator-external-output-v2";
}
export type InvestigatorCapabilities = InvestigatorMockCapabilities | InvestigatorExternalCapabilities;
export interface InvestigatorExternalDraft {
  schema_version: "investigator-external-output-v2";
  outcome: "hypotheses" | "abstained";
  abstention_reason: "insufficient_evidence" | "redacted_context" | null;
  observed_evidence_refs: InvestigatorRef[];
  hypotheses: {id: string; statement: string; epistemic_status: "unverified_hypothesis";
    supporting_refs: InvestigatorRef[]; weakening_refs: InvestigatorRef[]; missing_evidence_ids: string[]}[];
  missing_evidence: {id: string; question: string; hypothesis_ids: string[]; motivating_refs: InvestigatorRef[]}[];
  experiments: {id: string; hypothesis_ids: string[]; action: string; measurements_to_collect: string[];
    outcome_supporting_hypothesis: string; outcome_weakening_hypothesis: string; motivating_refs: InvestigatorRef[]}[];
  limitations: string[];
}
export interface InvestigatorExternalResult {
  status: "external_result" | "provider_refused";
  schema_version: "investigator-external-result-v2";
  mode: "openai";
  provider_label: "OpenAI · Experimental";
  requires_review: true;
  external_generation_performed: true;
  validation: "schema_and_references_checked_not_semantic_verification";
  context_digest: string;
  investigation: InvestigatorExternalDraft | null;
  observed_evidence: InvestigatorSourceRecord[];
  citations: InvestigatorCitation[];
  context_limitations: InvestigatorLimitation[];
  limitations: string[];
}
export type InvestigatorResult = InvestigatorMockResult | InvestigatorExternalResult;
