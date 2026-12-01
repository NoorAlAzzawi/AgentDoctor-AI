"""Ephemeral investigation orchestration; no store writes, persistence or fallback."""

import asyncio
import hmac

from ..models import Finding, Session
from .context import build_context
from .models import InvestigatorContext, PreviewRequest
from .output_models import CitationView, GenerationRequest, InvestigatorCapabilities, InvestigatorResult, NavigationTarget
from .providers import InvestigatorProvider, ProviderUnavailable
from .validation import validate_output
from .external_models import ExternalCapabilities, ExternalResult
from .external_validation import validate_external
from .openai_provider import ProviderRefused

EXECUTION_TIMEOUT_S = 2.0
LIMITATIONS = [
    "Mock / Development Mode: deterministic test templates, not an LLM or real AI reasoning.",
    "AI-generated · Requires review is an interface label; this output is generated only by a deterministic mock.",
    "This validates integration mechanics, not real-model grounding, semantic entailment or causation.",
    "Supporting and weakening references require engineering review. Hypotheses are unverified and may be contradicted by the cited evidence.",
    "The execution-state hypothesis concerns what followed dispatch; it is not an explanation of why dispatch occurred early.",
    "Deterministic findings, Failure Fingerprints and ML Behavioral Analysis are unchanged and authoritative within their existing meanings.",
    "Dispatch, completion, transcript commitment and audible delivery are distinct; terminal done does not establish audible disconnection timing.",
    "Context is bounded, redacted and untrusted; it is not the complete transcript. Proposed experiments have not been executed.",
]


class StaleContext(ValueError):
    pass


def capabilities(provider: InvestigatorProvider) -> InvestigatorCapabilities | ExternalCapabilities:
    if provider.mode == "openai":
        return ExternalCapabilities(generation_available=provider.available,
            external_generation_available=provider.available,
            availability="configured_not_connectivity_verified" if provider.available else "unavailable")
    enabled = provider.mode == "mock" and provider.available
    return InvestigatorCapabilities(mode="mock" if provider.mode == "mock" else "disabled", generation_available=enabled)


async def investigate(session: Session, finding: Finding, body: GenerationRequest,
                      provider: InvestigatorProvider) -> InvestigatorResult | ExternalResult:
    if not capabilities(provider).generation_available:
        raise ProviderUnavailable()
    options = PreviewRequest.model_validate(body.model_dump(exclude={"context_digest"}))
    built = build_context(session, finding, options)
    if not hmac.compare_digest(body.context_digest, built.preview.context_digest):
        raise StaleContext()
    # Frozen DTOs contain lists; isolate those too. A provider must not mutate
    # Phase 1's packet, registry or any canonical source object.
    safe_copy = InvestigatorContext.model_validate_json(built.preview.context.model_dump_json(by_alias=True))
    before = safe_copy.model_dump_json(by_alias=True)
    external = provider.mode == "openai"
    refused = False
    if external:
        try:
            raw = await provider.generate(safe_copy)
        except ProviderRefused:
            refused, raw = True, ""
    else:
        async with asyncio.timeout(EXECUTION_TIMEOUT_S):
            raw = await provider.generate(safe_copy)
    if safe_copy.model_dump_json(by_alias=True) != before:
        from .validation import InvalidInvestigation
        raise InvalidInvestigation("Investigator output rejected")
    context = built.preview.context
    external_limits = [
        "AI-generated · Requires review. Hypotheses are unverified, not findings or root-cause determinations.",
        "Citation validity does not establish entailment or causation; supporting and weakening references require review.",
        "Context is bounded, redacted and untrusted, not a complete transcript. Proposed experiments have not been executed.",
        "Dispatch, completion, transcript commitment and audible delivery are distinct; completion does not establish disconnection timing.",
        "ML unusualness does not establish failure or cause; recurrence does not establish a shared cause or independent reproduction.",
        "store=false does not guarantee zero provider retention. Local cancellation does not prove provider processing or billing stopped.",
    ]
    flags = [code for code in context.limitation_codes if code != "preview_only_no_generation"]
    if refused:
        return ExternalResult(status="provider_refused", context_digest=built.preview.context_digest,
            investigation=None, observed_evidence=[], citations=[], context_limitations=flags,
            limitations=external_limits)
    draft = validate_external(raw, context) if external else validate_output(raw, context)
    by_ref = {r.ref: r for r in context.records}
    all_sources = {**by_ref, **{g.ref: g for g in context.known_gaps}}
    used = set(draft.observed_evidence_refs)
    for h in draft.hypotheses:
        used.update(h.supporting_refs + h.weakening_refs)
    for item in [*draft.missing_evidence, *draft.experiments]:
        used.update(item.motivating_refs)
    citations = []
    for ref in sorted(used):
        record = all_sources[ref]
        target_ref = getattr(record, "turn_ref", None) or getattr(record, "event_ref", None) or ref
        canonical = built.registry.resolve(target_ref)
        navigation = None
        if canonical.session_id == session.id:
            if canonical.kind == "turn" and canonical.source_id in {t.id for t in session.turns}:
                navigation = NavigationTarget(turn_id=canonical.source_id)
            elif canonical.kind == "event" and canonical.source_id in {e.id for e in session.events}:
                navigation = NavigationTarget(event_id=canonical.source_id)
        citations.append(CitationView(ref=ref, record=record.model_copy(deep=True), navigation=navigation))
    common = dict(context_digest=built.preview.context_digest, investigation=draft,
        observed_evidence=[by_ref[ref].model_copy(deep=True) for ref in draft.observed_evidence_refs],
        citations=citations, context_limitations=flags)
    if external:
        return ExternalResult(status="external_result", **common, limitations=external_limits)
    return InvestigatorResult(**common, limitations=LIMITATIONS)
