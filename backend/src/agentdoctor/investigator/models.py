"""Strict outbound DTOs; canonical identifiers stay in the internal registry."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator, model_validator

from ..models import Category, FindingStatus, ToolExecutionData

Ref = Annotated[str, Field(pattern=r"^R[0-9]{3}$")]
Text = Annotated[str, Field(max_length=1600)]
Seconds = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Detector = Literal[
    "false_interruption_pause", "endpointing_timeout", "fragment_reply",
    "stt_missing_time_number", "stt_misunderstanding", "premature_goodbye",
    "premature_end_call", "talked_after_farewell", "stage_direction_spoken",
    "contradicts_instructions", "readback_mismatch",
]
LimitationCode = Literal[
    "preview_only_no_generation", "session_text_is_untrusted_data",
    "transcript_not_audio", "partial_context", "redacted_text_not_verbatim",
    "timing_semantics_differ", "role_confounded", "synthetic_validation_data",
    "context_does_not_establish_root_cause",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)


class PreviewRequest(StrictModel):
    finding_id: str = Field(min_length=1, max_length=240)
    neighboring_turns: Literal[0, 1, 2] = 1
    include_ml_context: Literal[False] = False
    include_recurrence_context: Literal[False] = False

    @field_validator("neighboring_turns", mode="before")
    @classmethod
    def integer_neighbors(cls, value):
        if type(value) is not int:
            raise ValueError("Neighbor count must be an integer")
        return value

    @field_validator("include_ml_context", "include_recurrence_context", mode="before")
    @classmethod
    def disabled_options(cls, value):
        if type(value) is not bool or value:
            raise ValueError("Context option is disabled in this phase")
        return value


class RecordBase(StrictModel):
    ref: Ref
    trust: Literal["untrusted_session_data"] = "untrusted_session_data"


class FindingRecord(RecordBase):
    kind: Literal["finding"] = "finding"
    detector: Detector
    category: Category
    status: FindingStatus


class TranscriptRecord(RecordBase):
    kind: Literal["transcript"] = "transcript"
    role: Literal["user", "agent"]
    text: Text
    redacted: bool
    start_s: Seconds | None
    end_s: Seconds | None
    committed_s: Seconds | None
    interrupted: bool


class StateData(StrictModel):
    previous: Literal["initializing", "listening", "speaking", "thinking", "away", "idle"] | None = Field(alias="from")
    to: Literal["initializing", "listening", "speaking", "thinking", "away", "idle"] | None


class FalseInterruptionData(StrictModel):
    resumed: bool | None


class OverlapData(StrictModel):
    is_interruption: bool | None
    probability: float | None = Field(ge=0, le=1)
    detection_delay_s: Seconds | None


class CloseData(StrictModel):
    reason: Literal["user_initiated", "participant_disconnected", "job_shutdown", "error", "unknown"]


class StateRecord(RecordBase):
    kind: Literal["agent_state", "user_state"]
    t_s: Seconds
    data: StateData


class FalseInterruptionRecord(RecordBase):
    kind: Literal["false_interruption"] = "false_interruption"
    t_s: Seconds
    data: FalseInterruptionData


class OverlapRecord(RecordBase):
    kind: Literal["overlapping_speech"] = "overlapping_speech"
    t_s: Seconds
    data: OverlapData


class CloseRecord(RecordBase):
    kind: Literal["session_close"] = "session_close"
    t_s: Seconds
    data: CloseData


class ToolRecord(RecordBase):
    kind: Literal["tool_execution"] = "tool_execution"
    t_s: Seconds
    data: ToolExecutionData

    @field_serializer("data")
    def lifecycle_data(self, value: ToolExecutionData):
        return value.model_dump(exclude_none=True)


class MetricRecord(RecordBase):
    kind: Literal["metric"] = "metric"
    turn_ref: Ref
    name: Literal["e2e_latency_s", "end_of_turn_delay_s", "transcription_delay_s",
                  "llm_ttft_s", "tts_ttfb_s", "playback_latency_s", "transcript_confidence"]
    value: float = Field(ge=0)
    unit: Literal["s", "reported_score"]


class ConfigRecord(RecordBase):
    kind: Literal["config"] = "config"
    key: Literal["allow_interruptions", "min_interruption_duration_s", "min_endpointing_delay_s",
                 "max_endpointing_delay_s", "preemptive_generation"]
    value: bool | float | None


class EvidenceRecord(RecordBase):
    kind: Literal["evidence"] = "evidence"
    evidence_kind: Literal["transcript", "metric", "event", "config"]
    excerpt: Text
    redacted: bool
    turn_ref: Ref | None
    event_ref: Ref | None
    t_s: Seconds | None
    time_basis: Literal["speech_start", "speech_end", "commit", "event", "unspecified"]


class AnnotationRecord(RecordBase):
    kind: Literal["annotation"] = "annotation"
    code: Literal["role_confounded"]
    origin: Literal["dataset_annotation"] = "dataset_annotation"


SourceRecord = Annotated[
    FindingRecord | TranscriptRecord | StateRecord | FalseInterruptionRecord | OverlapRecord |
    CloseRecord | ToolRecord | MetricRecord | ConfigRecord | EvidenceRecord | AnnotationRecord,
    Field(discriminator="kind"),
]


class KnownGap(StrictModel):
    ref: Ref
    description: Text
    redacted: bool
    origin: Literal["detector_missing_evidence"] = "detector_missing_evidence"


class Coverage(StrictModel):
    transcript_scope: Literal["selected_turns"] = "selected_turns"
    total_turn_count: int = Field(ge=0)
    included_turn_count: int = Field(ge=0)
    omitted_turn_count: int = Field(ge=0)
    omitted_event_count: int = Field(ge=0)
    neighboring_turns: Literal[0, 1, 2]
    truncated: bool


class InvestigatorContext(StrictModel):
    schema_version: Literal["investigator-context-v1"] = "investigator-context-v1"
    privacy_policy_version: Literal["outbound-v1"] = "outbound-v1"
    case_ref: Literal["case001"] = "case001"
    finding_ref: Ref
    evidence_refs: list[Ref] = Field(max_length=32)
    records: list[SourceRecord] = Field(max_length=80)
    known_gaps: list[KnownGap] = Field(max_length=12)
    coverage: Coverage
    limitation_codes: list[LimitationCode]

    @model_validator(mode="after")
    def valid_references(self):
        refs = [r.ref for r in self.records] + [g.ref for g in self.known_gaps]
        if len(refs) != len(set(refs)):
            raise ValueError("Duplicate local reference")
        by_ref = {r.ref: r for r in self.records}
        if not isinstance(by_ref.get(self.finding_ref), FindingRecord):
            raise ValueError("Missing finding reference")
        for ref in self.evidence_refs:
            if not isinstance(by_ref.get(ref), EvidenceRecord):
                raise ValueError("Invalid evidence reference")
        for r in self.records:
            if isinstance(r, (MetricRecord, EvidenceRecord)) and r.turn_ref is not None:
                if not isinstance(by_ref.get(r.turn_ref), TranscriptRecord):
                    raise ValueError("Invalid transcript reference")
            if isinstance(r, EvidenceRecord) and r.event_ref is not None:
                if r.event_ref not in by_ref or not isinstance(by_ref[r.event_ref],
                    (StateRecord, FalseInterruptionRecord, OverlapRecord, CloseRecord, ToolRecord)):
                    raise ValueError("Invalid event reference")
        return self


class ContextPreview(StrictModel):
    status: Literal["preview_only"] = "preview_only"
    context_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    context: InvestigatorContext
    generation_performed: Literal[False] = False
