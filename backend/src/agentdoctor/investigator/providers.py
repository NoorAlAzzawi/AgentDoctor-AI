"""Provider interface and explicit startup selection; no fallback or probes."""

from typing import Protocol

from .models import InvestigatorContext


class ProviderUnavailable(Exception):
    pass


class InvestigatorProvider(Protocol):
    mode: str
    available: bool

    async def generate(self, context: InvestigatorContext) -> str: ...


class DisabledProvider:
    mode = "disabled"
    available = False

    async def generate(self, context: InvestigatorContext) -> str:
        raise ProviderUnavailable()


class MockProvider:
    """Narrow tool-lifecycle template; other cases abstain, never improvise.

    This demonstrates wiring, not model intelligence, semantic grounding quality,
    root-cause determination or actual execution of a debugging experiment.
    """
    mode = "mock"
    available = True

    async def generate(self, context: InvestigatorContext) -> str:
        import json
        observations = [r.ref for r in context.records if r.kind not in ("finding", "annotation")][:8]
        starts = [r for r in context.records if r.kind == "tool_execution" and r.data.phase == "started"]
        policy = [r.ref for r in context.records if r.kind == "evidence" and r.evidence_kind == "config" and "end_call" in r.excerpt]
        finding = next((r for r in context.records if r.kind == "finding"), None)
        draft = dict(schema_version="investigator-output-v1", outcome="abstained",
                     abstention_reason="insufficient_evidence", observed_evidence_refs=observations,
                     hypotheses=[], missing_evidence=[], experiments=[])
        if (finding is None or finding.detector != "premature_end_call"
                or finding.status != "confirmed" or finding.category != "tool_execution"):
            draft["abstention_reason"] = "unsupported_mock_context"
            return json.dumps(draft, sort_keys=True)
        if not starts or not policy:
            return json.dumps(draft, sort_keys=True)
        if len(starts) > 5:
            draft["abstention_reason"] = "unsupported_mock_context"
            return json.dumps(draft, sort_keys=True)
        terminal = [r for r in context.records if r.kind == "tool_execution" and r.data.phase == "ended"
                    and r.data.call_ref in {s.data.call_ref for s in starts}]
        done = [r.ref for r in terminal if r.data.status == "done"]
        incomplete = [r.ref for r in terminal if r.data.status in ("error", "cancelled")]
        primary = [r.ref for r in starts] + [policy[0]]
        transcript_refs = [r.ref for r in context.records if r.kind == "transcript"][-2:]
        draft.update(outcome="hypotheses", abstention_reason=None, observed_evidence_refs=list(dict.fromkeys(
            [*primary, *[r.ref for r in terminal], *transcript_refs][:12])), hypotheses=[
            dict(id="H001", statement="The closing-policy gate may not have been enforced before dispatch.",
                 epistemic_status="unverified_hypothesis", supporting_refs=primary+transcript_refs, weakening_refs=[], missing_evidence_ids=["M001"]),
            dict(id="H002", statement="Tool execution may have remained incomplete after dispatch.",
                 epistemic_status="unverified_hypothesis", supporting_refs=incomplete[:8] or [starts[0].ref],
                 weakening_refs=done[:8], missing_evidence_ids=["M001"]),
        ], missing_evidence=[dict(id="M001", question="What do independent policy-state, tool-execution and audio/playout traces show at the cited times?",
            hypothesis_ids=["H001", "H002"], motivating_refs=primary)], experiments=[dict(
            id="X001", hypothesis_ids=["H001", "H002"],
            action="Repeat the scenario with an explicit closing-policy gate, changing only that gate and collecting independent timing traces.",
            measurements_to_collect=["policy state at dispatch", "tool dispatch and terminal status", "transcript commitment and audio/playout timing"],
            outcome_supporting_hypothesis="If policy enforcement changes the behavior while execution completes, that would support investigating the policy gate rather than incomplete execution; it would not prove causation.",
            outcome_weakening_hypothesis="If independent traces show complete execution, that would weaken incomplete execution as an explanation; completion alone would not establish audible disconnection timing.",
            motivating_refs=primary)])
        return json.dumps(draft, sort_keys=True)


def provider_for_mode(mode: str) -> InvestigatorProvider:
    if mode == "openai":
        import os
        from .openai_provider import OpenAIProvider
        return OpenAIProvider(os.getenv("OPENAI_API_KEY"))
    return MockProvider() if mode == "mock" else DisabledProvider()
