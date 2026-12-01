"""Deterministic bounded projection of one authoritative finding. No generation."""

import hashlib
import json
import math
import re
from dataclasses import dataclass

from ..models import Finding, Session, TimelineEvent
from .citations import CanonicalSource, CitationRegistry
from .models import (
    AnnotationRecord, CloseData, CloseRecord, ConfigRecord, ContextPreview, Coverage,
    EvidenceRecord, FalseInterruptionData, FalseInterruptionRecord, FindingRecord,
    InvestigatorContext, KnownGap, MetricRecord, OverlapData, OverlapRecord,
    PreviewRequest, StateData, StateRecord, ToolRecord, TranscriptRecord,
)
from .redaction import OutboundRedactor, PrivacyBoundaryError

MAX_TURNS = 12
MAX_BYTES = 24000


class ContextBoundaryError(ValueError):
    """Safe generic boundary failure, without source data."""


@dataclass(frozen=True)
class BuiltContext:
    preview: ContextPreview
    registry: CitationRegistry


def project_event(event: TimelineEvent, ref: str):
    """Construct explicit payloads, never copy arbitrary event data/errors."""
    data = event.data
    base = dict(ref=ref, t_s=event.t_s)
    if event.type in ("agent_state", "user_state"):
        return StateRecord(**base, kind=event.type,
                           data=StateData(**{"from": data.get("from"), "to": data.get("to")}))
    if event.type == "false_interruption":
        return FalseInterruptionRecord(**base, data=FalseInterruptionData(resumed=data.get("resumed")))
    if event.type == "overlapping_speech":
        return OverlapRecord(**base, data=OverlapData(is_interruption=data.get("is_interruption"),
                            probability=data.get("probability"), detection_delay_s=data.get("detection_delay_s")))
    if event.type == "session_close":
        reason = data.get("reason")
        if reason not in {"user_initiated", "participant_disconnected", "job_shutdown", "error"}:
            reason = "unknown"
        return CloseRecord(**base, data=CloseData(reason=reason))
    if event.type == "tool_execution":
        if data.get("tool_name") != "end_call":
            raise PrivacyBoundaryError("Unsupported outbound tool name")
        # ToolExecutionData validates phase/status and normalized local call ref.
        return ToolRecord(**base, data={k: data[k] for k in ("tool_name", "call_ref", "phase", "status") if k in data})
    raise ContextBoundaryError("Unsupported event")


def build_context(session: Session, finding: Finding, options: PreviewRequest) -> BuiltContext:
    """Caller supplies an existing registry finding; API resolves it server-side.

    All included source text remains untrusted, even a recognized policy quote.
    No raw IDs, labels, full instructions, notes or cause statements are exported.
    """
    if finding.session_id != session.id or finding.id != options.finding_id:
        raise ContextBoundaryError("Invalid finding reference")
    try:
        return _build(session, finding, options)
    except (PrivacyBoundaryError, ContextBoundaryError):
        raise
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ContextBoundaryError("Safe context projection unavailable") from None


def _build(session: Session, finding: Finding, options: PreviewRequest) -> BuiltContext:
    turns = sorted(session.turns, key=lambda t: (t.index, t.id))
    events = sorted(session.events, key=lambda e: (e.t_s, e.id))
    if (len({t.id for t in turns}) != len(turns) or len({e.id for e in events}) != len(events)
            or any(not re.fullmatch(r"t[0-9]{3,}", t.id) for t in turns)
            or any(not re.fullmatch(r"e[0-9]{3,}", e.id) for e in events)):
        raise ContextBoundaryError("Ambiguous source references")
    by_turn, by_event = {t.id: t for t in turns}, {e.id: e for e in events}
    required = set(finding.turn_ids) | {e.turn_id for e in finding.evidence if e.turn_id}
    required_events = {e.event_id for e in finding.evidence if e.event_id}
    if not required <= by_turn.keys() or not required_events <= by_event.keys():
        raise ContextBoundaryError("Unresolved citation")
    if (not finding.evidence or len(finding.evidence) > 32 or len(required) > MAX_TURNS
            or len(finding.root_cause.missing_evidence) > 12):
        raise ContextBoundaryError("Context limit or insufficient evidence")
    selected_events = set(required_events)
    if finding.detector == "false_interruption_pause":
        # The next user-state edge bounds the triggering activity burst. It is
        # contextual telemetry, not a new finding or an inferred audio span.
        for event in events:
            if event.id in required_events and event.type == "user_state" and event.data.get("to") == "speaking":
                following = next((e for e in events if e.type == "user_state" and e.t_s > event.t_s), None)
                if following:
                    selected_events.add(following.id)
    selected = set(required)
    neighbors = []
    for i, turn in enumerate(turns):
        if turn.id in required:
            for j in range(max(0, i-options.neighboring_turns), min(len(turns), i+options.neighboring_turns+1)):
                if turns[j].id not in required and turns[j].id not in neighbors:
                    neighbors.append(turns[j].id)
    selected.update(neighbors[:MAX_TURNS-len(selected)])
    registry = CitationRegistry()
    def ref(kind, identifier):
        return registry.add(CanonicalSource(session.id, finding.id, kind, identifier))
    records = [FindingRecord(ref=ref("finding", finding.id), detector=finding.detector,
                             category=finding.category, status=finding.status)]
    redactor = OutboundRedactor(session.agent_instructions)
    identity = finding.detector == "contradicts_instructions"
    schedule = finding.detector in {"readback_mismatch", "stt_missing_time_number"}
    turn_refs, event_refs = {}, {}
    for turn in turns:
        if turn.id not in selected:
            continue
        local = ref("turn", turn.id)
        turn_refs[turn.id] = local
        text, redacted = redactor.text(turn.text, identity_semantics=identity, preserve_schedule=schedule)
        records.append(TranscriptRecord(ref=local, role=turn.speaker, text=text, redacted=redacted,
                        start_s=turn.start_s, end_s=turn.end_s, committed_s=turn.committed_s,
                        interrupted=turn.interrupted))
    for event in events:
        if event.id in selected_events:
            local = ref("event", event.id)
            event_refs[event.id] = local
            records.append(project_event(event, local))
    metric_names = {
        "endpointing_timeout": ("end_of_turn_delay_s", "e2e_latency_s"),
        "fragment_reply": ("end_of_turn_delay_s", "e2e_latency_s"),
        "false_interruption_pause": ("e2e_latency_s",),
        "stt_missing_time_number": ("transcript_confidence",),
        "stt_misunderstanding": ("transcript_confidence",),
    }.get(finding.detector, ())
    for turn in turns:
        if turn.id not in required:
            continue
        for name in metric_names:
            value = turn.transcript_confidence if name == "transcript_confidence" else getattr(turn.metrics, name)
            if value is None:
                continue
            if not math.isfinite(value) or value < 0 or (name == "transcript_confidence" and value > 1):
                raise ContextBoundaryError("Invalid source measurement")
            records.append(MetricRecord(ref=ref("metric", f"{turn.id}.{name}"), turn_ref=turn_refs[turn.id],
                           name=name, value=value, unit="reported_score" if name == "transcript_confidence" else "s"))
    config_keys = {
        "endpointing_timeout": ("max_endpointing_delay_s",),
        "fragment_reply": ("max_endpointing_delay_s",),
        "false_interruption_pause": ("allow_interruptions", "min_interruption_duration_s"),
    }.get(finding.detector, ())
    for key in config_keys:
        value = getattr(session.config, key)
        if value is not None and not isinstance(value, bool) and (not math.isfinite(value) or value < 0):
            raise ContextBoundaryError("Invalid source configuration")
        records.append(ConfigRecord(ref=ref("config", key), key=key, value=value))
    evidence_refs = []
    for i, evidence in enumerate(finding.evidence):
        time_basis = "unspecified"
        if evidence.event_id:
            event = by_event[evidence.event_id]
            if evidence.t_s is not None and evidence.t_s != event.t_s:
                raise ContextBoundaryError("Inconsistent event citation")
            time_basis = "event"
        elif evidence.turn_id and evidence.t_s is not None:
            turn = by_turn[evidence.turn_id]
            matches = [("speech_start", turn.start_s), ("speech_end", turn.end_s), ("commit", turn.committed_s)]
            time_basis = next((name for name, time in matches if time == evidence.t_s), "unspecified")
            if time_basis == "unspecified":
                raise ContextBoundaryError("Inconsistent transcript citation")
        excerpt, redacted = redactor.text(evidence.value, identity_semantics=identity, preserve_schedule=schedule)
        local = ref("evidence", str(i))
        evidence_refs.append(local)
        records.append(EvidenceRecord(ref=local, evidence_kind=evidence.kind, excerpt=excerpt, redacted=redacted,
                       turn_ref=turn_refs.get(evidence.turn_id), event_ref=event_refs.get(evidence.event_id),
                       t_s=evidence.t_s, time_basis=time_basis))
    gaps = []
    for i, text in enumerate(finding.root_cause.missing_evidence):
        description, redacted = redactor.text(text)
        gaps.append(KnownGap(ref=ref("gap", str(i)), description=description, redacted=redacted))
    limitations = ["preview_only_no_generation", "session_text_is_untrusted_data", "transcript_not_audio",
                   "timing_semantics_differ", "context_does_not_establish_root_cause"]
    if (session.notes or "").lower().startswith("role-confounded:"):
        records.append(AnnotationRecord(ref=ref("annotation", "notes.role_confounded"), code="role_confounded"))
        limitations.append("role_confounded")
    if session.synthetic or session.source.synthetic:
        limitations.append("synthetic_validation_data")
    if len(selected) < len(turns) or len(selected_events) < len(events):
        limitations.append("partial_context")
    if any(getattr(r, "redacted", False) for r in [*records, *gaps]):
        limitations.append("redacted_text_not_verbatim")
    context = InvestigatorContext(finding_ref=records[0].ref, evidence_refs=evidence_refs, records=records,
        known_gaps=gaps, coverage=Coverage(total_turn_count=len(turns), included_turn_count=len(selected),
        omitted_turn_count=len(turns)-len(selected), omitted_event_count=len(events)-len(selected_events),
        neighboring_turns=options.neighboring_turns, truncated=len(selected-required) < len(neighbors)),
        limitation_codes=limitations)
    # Bind both the safe view and internal canonical identities, but never export
    # the registry, raw text or private payloads. No state/cache is persisted.
    payload = dict(context=context.model_dump(mode="json", by_alias=True), bindings=registry.bindings())
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(context.model_dump_json(by_alias=True).encode()) > MAX_BYTES:
        raise ContextBoundaryError("Context limit exceeded")
    digest = hashlib.sha256(encoded).hexdigest()
    return BuiltContext(ContextPreview(context_digest=digest, context=context), registry)
