"""Regenerate contracts/ from the real API and demo data.

    uv run python scripts/build_contract_examples.py

Writes real API responses (health, sessions, session, findings, compare, and per-session
detail + findings under examples/by-session/), plus findings.illustrative.json: the
hand-assembled Phase 2A example, kept so existing frontend mocks keep working. Every value
in it is looked up from session s03's data (ids, timestamps, text), not typed in.
"""

import json
import asyncio
from pathlib import Path
import httpx

from fastapi.testclient import TestClient

from agentdoctor.api import app
from agentdoctor.models import (
    Evidence,
    Finding,
    FindingsResponse,
    RootCause,
    Session,
    TimeRange,
)
from agentdoctor.store import load_session
from agentdoctor.investigator.providers import DisabledProvider, MockProvider
from agentdoctor.investigator.openai_provider import OpenAIProvider
from agentdoctor.investigator.service import investigate
from agentdoctor.investigator.output_models import GenerationRequest
from agentdoctor.investigator.models import InvestigatorContext
from agentdoctor.detectors import run_detectors

OUT = Path(__file__).resolve().parents[2] / "contracts"
SESSION_A, SESSION_B = "s03-workshop-ab-script", "s04-recommended-ab-script"


def write(name: str, data) -> None:
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    print(f"wrote {path.relative_to(OUT.parent)}")


def false_interruption_findings(s: Session) -> list[Finding]:
    findings = []
    for fi in (e for e in s.events if e.type == "false_interruption"):
        before = [e for e in s.events if e.t_s <= fi.t_s]
        paused = next(e for e in reversed(before) if e.type == "agent_state" and e.data["to"] == "listening")
        trigger = next(e for e in reversed(before) if e.type == "user_state" and e.data["to"] == "speaking")
        released = next(e for e in s.events if e.t_s > trigger.t_s and e.type == "user_state")
        turn = next(t for t in s.turns if t.speaker == "agent" and t.start_s <= fi.t_s <= t.end_s)
        started = next(e for e in reversed(before) if e.type == "agent_state" and e.data["to"] == "speaking"
                       and e.t_s <= trigger.t_s)
        pause_s = round(fi.t_s - paused.t_s, 2)
        findings.append(Finding(
            id=f"{s.id}:false-interruption:{fi.id}",
            session_id=s.id,
            detector="false_interruption_pause",
            title=f"Agent paused mid-reply for {pause_s}s, then resumed",
            summary=(f"A {round(released.t_s - trigger.t_s, 2)}s burst of user voice activity paused the "
                     f"agent's reply. No transcript followed, so the agent resumed after {pause_s}s."),
            category="turn_taking",
            severity="medium",
            status="confirmed",
            time_range=TimeRange(start_s=started.t_s, end_s=fi.t_s),
            turn_ids=[turn.id],
            evidence=[
                Evidence(kind="transcript", label="Agent reply that was paused", value=turn.text,
                         turn_id=turn.id, t_s=turn.start_s),
                Evidence(kind="event", label="User voice activity started",
                         value=f"{round(trigger.t_s - started.t_s, 2)}s after the agent started speaking",
                         event_id=trigger.id, t_s=trigger.t_s),
                Evidence(kind="event", label="Agent audio paused", value="speaking → listening",
                         event_id=paused.id, t_s=paused.t_s),
                Evidence(kind="event", label="False interruption, speech resumed", value="resumed=true",
                         event_id=fi.id, t_s=fi.t_s),
            ],
            root_cause=RootCause(
                statement="Possible acoustic echo: the microphone may have picked up the agent's own "
                          "voice shortly after it started speaking.",
                confidence="possible",
                missing_evidence=[
                    "Microphone audio at the trigger time (voice, noise, or echo?)",
                    "A repeat of the same script with headphones",
                ],
            ),
            next_steps=[
                "Listen to the microphone channel around the trigger time.",
                "Re-run the same script with headphones and compare false-interruption counts.",
                "Consider lowering false_interruption_timeout to shorten the audible gap.",
            ],
        ))
    return findings


def suspicious_short_transcript_finding(s: Session) -> Finding:
    cut = next(t for t in s.turns if t.speaker == "agent" and t.interrupted and t.text == "Oh,")
    short = s.turns[cut.index + 1]
    reply = s.turns[cut.index + 2]
    return Finding(
        id=f"{s.id}:short-transcript:{short.id}",
        session_id=s.id,
        detector="short_transcript_interrupt",
        title=f"One-word transcript {short.text!r} cut off the agent and changed its reply",
        summary="The agent was interrupted by a very short user transcript, then answered it as if "
                "the caller had gone silent.",
        category="speech_recognition",
        severity="low",
        status="suspected",
        time_range=TimeRange(start_s=cut.start_s, end_s=reply.end_s),
        turn_ids=[cut.id, short.id, reply.id],
        evidence=[
            Evidence(kind="transcript", label="Agent reply cut off", value=cut.text, turn_id=cut.id, t_s=cut.start_s),
            Evidence(kind="transcript", label="Short user transcript", value=short.text, turn_id=short.id,
                     t_s=short.start_s),
            Evidence(kind="metric", label="User speech duration",
                     value=f"{round(short.end_s - short.start_s, 2)}s", turn_id=short.id),
            Evidence(kind="transcript", label="Agent's next reply", value=reply.text, turn_id=reply.id,
                     t_s=reply.start_s),
        ],
        root_cause=RootCause(
            statement="Speech-to-text may have transcribed a brief sound as a word. The data can't tell "
                      "whether the tester actually said it.",
            confidence="possible",
            missing_evidence=["Microphone audio for this turn", "STT confidence for the word"],
        ),
        next_steps=[
            "Listen to the microphone channel for this turn.",
            "Check whether a minimum interruption word count would have prevented the cut-off.",
        ],
    )


def generate(client: TestClient) -> None:
    write("examples/health.json", client.get("/api/health").json())
    write("examples/sessions.json", client.get("/api/sessions").json())
    write("examples/session.json", client.get(f"/api/sessions/{SESSION_A}").json())
    write("examples/findings.json", client.get(f"/api/sessions/{SESSION_A}/findings").json())
    write("examples/compare.json", client.get(f"/api/compare?a={SESSION_A}&b={SESSION_B}").json())
    write("examples/fingerprints.json", client.get("/api/fingerprints").json())
    # Preview only: no provider, generated hypotheses or persisted runtime context.
    investigation_id = "s09-recommended-closing-policy"
    finding_id = client.get(f"/api/sessions/{investigation_id}/findings").json()["findings"][0]["id"]
    preview = client.post(f"/api/sessions/{investigation_id}/investigator/context", json={"finding_id": finding_id})
    preview.raise_for_status()
    write("examples/investigator-context.json", preview.json())
    # Contract fixtures explicitly select local providers, independent of the
    # developer's environment. No runtime context/result is persisted by the API.
    original_provider = client.app.state.investigator_provider
    try:
        client.app.state.investigator_provider = DisabledProvider()
        write("examples/investigator-capabilities.json", client.get("/api/investigator/capabilities").json())
        client.app.state.investigator_provider = MockProvider()
        result = client.post(f"/api/sessions/{investigation_id}/investigator", json={
            "finding_id": finding_id, "context_digest": preview.json()["context_digest"]})
        result.raise_for_status()
        write("examples/investigator-result.mock.json", result.json())
        # Synthetic adapter fixture, NEVER a real model response. MockTransport
        # prevents network access; no environment credentials are read here.
        draft = result.json()["investigation"]
        draft["schema_version"] = "investigator-external-output-v2"
        draft["limitations"] = ["Synthetic adapter fixture, not real-model output. Bounded context does not establish causation."]
        async def external_fixture():
            envelope = {"status": "completed", "error": None, "output": [{"type": "message",
                "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": json.dumps(draft)}]}]}
            provider = OpenAIProvider("offline-dummy-credential", transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json=envelope)))
            session = load_session(investigation_id)
            finding = next(f for f in run_detectors(session) if f.id == finding_id)
            try:
                return await investigate(session, finding, GenerationRequest(finding_id=finding_id,
                    context_digest=preview.json()["context_digest"]), provider)
            finally:
                await provider.aclose()
        write("examples/investigator-result.external.synthetic.json", {
            "fixture_kind": "synthetic_adapter_fixture_not_real_model_output",
            "result": asyncio.run(external_fixture()).model_dump(mode="json")})
        other_id = SESSION_A
        other_finding = client.get(f"/api/sessions/{other_id}/findings").json()["findings"][0]["id"]
        other_preview = client.post(f"/api/sessions/{other_id}/investigator/context", json={"finding_id": other_finding})
        other_preview.raise_for_status()
        abstained = client.post(f"/api/sessions/{other_id}/investigator", json={
            "finding_id": other_finding, "context_digest": other_preview.json()["context_digest"]})
        abstained.raise_for_status()
        write("examples/investigator-abstained.mock.json", abstained.json())
    finally:
        client.app.state.investigator_provider = original_provider
    # Every session's detail and findings, so the frontend's mock mode can open any session.
    for summary in client.get("/api/sessions").json():
        sid = summary["id"]
        write(f"examples/by-session/{sid}.session.json", client.get(f"/api/sessions/{sid}").json())
        write(f"examples/by-session/{sid}.findings.json", client.get(f"/api/sessions/{sid}/findings").json())
        write(f"examples/by-session/{sid}.ml-analysis.json", client.get(f"/api/sessions/{sid}/ml-analysis").json())

    s = load_session(SESSION_A)
    illustrative = FindingsResponse(
        session_id=s.id,
        detectors_run=["false_interruption_pause", "short_transcript_interrupt"],
        findings=false_interruption_findings(s) + [suspicious_short_transcript_finding(s)],
    )
    write("examples/findings.illustrative.json", illustrative.model_dump(mode="json"))
    write("openapi.json", app.openapi())


def main() -> None:
    with TestClient(app) as client:
        generate(client)


if __name__ == "__main__":
    main()
