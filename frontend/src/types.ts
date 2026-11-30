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
