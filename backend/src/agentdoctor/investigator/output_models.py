"""Strict mock-integration output. Closed prose templates are NOT an LLM verifier."""

from typing import Annotated, Literal

from pydantic import Field

from .models import KnownGap, LimitationCode, PreviewRequest, Ref, SourceRecord, StrictModel

HypothesisID = Annotated[str, Field(pattern=r"^H[0-9]{3}$")]
MissingID = Annotated[str, Field(pattern=r"^M[0-9]{3}$")]
ExperimentID = Annotated[str, Field(pattern=r"^X[0-9]{3}$")]


class GenerationRequest(PreviewRequest):
    context_digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class Hypothesis(StrictModel):
    id: HypothesisID
    statement: Literal[
        "The closing-policy gate may not have been enforced before dispatch.",
        "Tool execution may have remained incomplete after dispatch.",
    ]
    epistemic_status: Literal["unverified_hypothesis"]
    supporting_refs: list[Ref] = Field(min_length=1, max_length=8)
    weakening_refs: list[Ref] = Field(max_length=8)
    missing_evidence_ids: list[MissingID] = Field(min_length=1, max_length=4)


class MissingEvidence(StrictModel):
    id: MissingID
    question: Literal["What do independent policy-state, tool-execution and audio/playout traces show at the cited times?"]
    hypothesis_ids: list[HypothesisID] = Field(min_length=1, max_length=3)
    motivating_refs: list[Ref] = Field(min_length=1, max_length=8)


class Experiment(StrictModel):
    id: ExperimentID
    hypothesis_ids: list[HypothesisID] = Field(min_length=1, max_length=3)
    action: Literal["Repeat the scenario with an explicit closing-policy gate, changing only that gate and collecting independent timing traces."]
    measurements_to_collect: list[Literal["policy state at dispatch", "tool dispatch and terminal status", "transcript commitment and audio/playout timing"]] = Field(min_length=1, max_length=3)
    outcome_supporting_hypothesis: Literal["If policy enforcement changes the behavior while execution completes, that would support investigating the policy gate rather than incomplete execution; it would not prove causation."]
    outcome_weakening_hypothesis: Literal["If independent traces show complete execution, that would weaken incomplete execution as an explanation; completion alone would not establish audible disconnection timing."]
    motivating_refs: list[Ref] = Field(min_length=1, max_length=8)


class InvestigatorDraft(StrictModel):
    schema_version: Literal["investigator-output-v1"]
    outcome: Literal["hypotheses", "abstained"]
    abstention_reason: Literal["insufficient_evidence", "unsupported_mock_context"] | None
    observed_evidence_refs: list[Ref] = Field(max_length=12)
    hypotheses: list[Hypothesis] = Field(max_length=3)
    missing_evidence: list[MissingEvidence] = Field(max_length=4)
    experiments: list[Experiment] = Field(max_length=3)


class InvestigatorCapabilities(StrictModel):
    mode: Literal["disabled", "mock"]
    generation_available: bool
    external_generation_available: Literal[False] = False
    context_schema_version: Literal["investigator-context-v1"] = "investigator-context-v1"
    output_schema_version: Literal["investigator-output-v1"] = "investigator-output-v1"


class NavigationTarget(StrictModel):
    turn_id: str | None = Field(default=None, pattern=r"^t[0-9]{3,}$")
    event_id: str | None = Field(default=None, pattern=r"^e[0-9]{3,}$")


class CitationView(StrictModel):
    ref: Ref
    record: SourceRecord | KnownGap
    navigation: NavigationTarget | None


class InvestigatorResult(StrictModel):
    status: Literal["mock_result"] = "mock_result"
    schema_version: Literal["investigator-result-v1"] = "investigator-result-v1"
    mode: Literal["mock"] = "mock"
    provider_label: Literal["Deterministic mock / test output — no LLM called"] = "Deterministic mock / test output — no LLM called"
    requires_review: Literal[True] = True
    external_generation_performed: Literal[False] = False
    validation: Literal["schema_and_references_checked_not_semantic_verification"] = "schema_and_references_checked_not_semantic_verification"
    context_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    investigation: InvestigatorDraft
    observed_evidence: list[SourceRecord] = Field(max_length=12)
    citations: list[CitationView] = Field(max_length=92)
    context_limitations: list[LimitationCode]
    limitations: list[str] = Field(max_length=16)
