"""Bounded external prose, separate from the unchanged mock v1 templates."""

from typing import Annotated, Literal

from pydantic import Field

from .models import Ref, SourceRecord, StrictModel, LimitationCode
from .output_models import CitationView, HypothesisID, MissingID, ExperimentID

Prose = Annotated[str, Field(min_length=1, max_length=600)]
ShortProse = Annotated[str, Field(min_length=1, max_length=240)]


class ExternalHypothesis(StrictModel):
    id: HypothesisID
    statement: Prose
    epistemic_status: Literal["unverified_hypothesis"]
    supporting_refs: list[Ref] = Field(min_length=1, max_length=8)
    weakening_refs: list[Ref] = Field(max_length=8)
    missing_evidence_ids: list[MissingID] = Field(min_length=1, max_length=4)


class ExternalMissingEvidence(StrictModel):
    id: MissingID
    question: Prose
    hypothesis_ids: list[HypothesisID] = Field(min_length=1, max_length=3)
    motivating_refs: list[Ref] = Field(min_length=1, max_length=8)


class ExternalExperiment(StrictModel):
    id: ExperimentID
    hypothesis_ids: list[HypothesisID] = Field(min_length=1, max_length=3)
    action: Prose
    measurements_to_collect: list[ShortProse] = Field(min_length=1, max_length=3)
    outcome_supporting_hypothesis: Prose
    outcome_weakening_hypothesis: Prose
    motivating_refs: list[Ref] = Field(min_length=1, max_length=8)


class ExternalDraft(StrictModel):
    schema_version: Literal["investigator-external-output-v2"]
    outcome: Literal["hypotheses", "abstained"]
    abstention_reason: Literal["insufficient_evidence", "redacted_context"] | None
    observed_evidence_refs: list[Ref] = Field(max_length=12)
    hypotheses: list[ExternalHypothesis] = Field(max_length=3)
    missing_evidence: list[ExternalMissingEvidence] = Field(max_length=4)
    experiments: list[ExternalExperiment] = Field(max_length=3)
    limitations: list[ShortProse] = Field(min_length=1, max_length=4)


class ExternalCapabilities(StrictModel):
    mode: Literal["openai"] = "openai"
    generation_available: bool
    external_generation_available: bool
    provider_label: Literal["OpenAI · Experimental"] = "OpenAI · Experimental"
    model_label: Literal["gpt-5.4-2026-03-05"] = "gpt-5.4-2026-03-05"
    availability: Literal["configured_not_connectivity_verified", "unavailable"]
    context_schema_version: Literal["investigator-context-v1"] = "investigator-context-v1"
    output_schema_version: Literal["investigator-external-output-v2"] = "investigator-external-output-v2"


class ExternalResult(StrictModel):
    status: Literal["external_result", "provider_refused"]
    schema_version: Literal["investigator-external-result-v2"] = "investigator-external-result-v2"
    mode: Literal["openai"] = "openai"
    provider_label: Literal["OpenAI · Experimental"] = "OpenAI · Experimental"
    requires_review: Literal[True] = True
    external_generation_performed: Literal[True] = True
    validation: Literal["schema_and_references_checked_not_semantic_verification"] = "schema_and_references_checked_not_semantic_verification"
    context_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    investigation: ExternalDraft | None
    observed_evidence: list[SourceRecord] = Field(max_length=12)
    citations: list[CitationView] = Field(max_length=92)
    context_limitations: list[LimitationCode]
    limitations: list[str] = Field(max_length=16)
