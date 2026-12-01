"""Deterministic mock wiring only; these tests establish no LLM grounding quality."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agentdoctor.api import app
from agentdoctor.detectors import run_detectors
from agentdoctor.fingerprints import build_fingerprints
from agentdoctor.models import Session
from agentdoctor.store import DEFAULT_DATA_DIR
from agentdoctor.investigator.context import build_context
from agentdoctor.investigator.models import PreviewRequest
from agentdoctor.investigator.output_models import GenerationRequest, InvestigatorResult
from agentdoctor.investigator.providers import DisabledProvider, MockProvider, ProviderUnavailable, provider_for_mode
from agentdoctor.investigator.service import StaleContext, investigate
from agentdoctor.investigator.validation import InvalidInvestigation, validate_output


@pytest.fixture
def selected():
    s = Session.model_validate_json((DEFAULT_DATA_DIR / "s09-recommended-closing-policy.json").read_text())
    f = next(f for f in run_detectors(s) if f.detector == "premature_end_call")
    p = build_context(s, f, PreviewRequest(finding_id=f.id))
    return s, f, p, GenerationRequest(finding_id=f.id, context_digest=p.preview.context_digest)


def raw_draft(context):
    return asyncio.run(MockProvider().generate(context))


def test_mock_determinism_validation_and_canonical_reconstruction(selected):
    s, f, packet, body = selected
    before = packet.preview.model_dump_json()
    first = asyncio.run(investigate(s, f, body, MockProvider()))
    assert first == asyncio.run(investigate(s, f, body, MockProvider()))
    assert first.mode == "mock" and first.requires_review and not first.external_generation_performed
    assert len(first.investigation.hypotheses) == 2
    assert all(h.epistemic_status == "unverified_hypothesis" for h in first.investigation.hypotheses)
    assert first.investigation.hypotheses[1].weakening_refs
    records = {r.ref: r for r in packet.preview.context.records}
    assert first.observed_evidence == [records[r] for r in first.investigation.observed_evidence_refs]
    assert any(c.navigation and c.navigation.event_id == "e053" for c in first.citations)
    assert any(c.navigation and c.navigation.turn_id for c in first.citations)
    assert any(c.record.kind == "evidence" and c.record.evidence_kind == "config" and c.navigation is None for c in first.citations)
    assert packet.preview.model_dump_json() == before


@pytest.mark.parametrize("change", [
    "unknown_citation", "observed_prose", "extra_status", "duplicate_hypothesis", "invalid_hypothesis_id",
    "unknown_missing_id", "unknown_experiment_hypothesis", "duplicate_experiment", "unsupported_fact",
    "missing_experiment", "finding_as_observation", "duplicate_reference", "unknown_weakening_ref",
])
def test_rejects_entire_invalid_output(selected, change):
    _, _, packet, _ = selected
    context = packet.preview.context
    data = json.loads(raw_draft(context))
    if change == "unknown_citation": data["hypotheses"][0]["supporting_refs"] = ["R999"]
    elif change == "observed_prose": data["observed_evidence"] = "The model caused the failure."
    elif change == "extra_status": data["hypotheses"][0]["confidence"] = .99
    elif change == "duplicate_hypothesis": data["hypotheses"].append(data["hypotheses"][0])
    elif change == "invalid_hypothesis_id": data["hypotheses"][0]["id"] = "confirmed"
    elif change == "unknown_missing_id": data["hypotheses"][0]["missing_evidence_ids"] = ["M999"]
    elif change == "unknown_experiment_hypothesis": data["experiments"][0]["hypothesis_ids"] = ["H999"]
    elif change == "duplicate_experiment": data["experiments"].append(data["experiments"][0])
    elif change == "unsupported_fact": data["hypotheses"][0]["statement"] = "The LLM definitely caused immediate disconnection."
    elif change == "missing_experiment": data["experiments"] = []
    elif change == "finding_as_observation": data["observed_evidence_refs"] = [context.finding_ref]
    elif change == "duplicate_reference": data["observed_evidence_refs"] *= 2
    else: data["hypotheses"][0]["weakening_refs"] = ["R999"]
    with pytest.raises(InvalidInvestigation, match="output rejected"):
        validate_output(json.dumps(data), context)


@pytest.mark.parametrize("raw", ["not json", "[]", '{"outcome":NaN}', '{"schema_version":"a","schema_version":"b"}', "x"*16001])
def test_malformed_and_oversized_outputs_rejected(selected, raw):
    with pytest.raises(InvalidInvestigation):
        validate_output(raw, selected[2].preview.context)


def test_stale_context_never_calls_provider(selected):
    s, f, packet, body = selected
    with patch.object(MockProvider, "generate", side_effect=AssertionError("should not call")):
        with pytest.raises(StaleContext):
            asyncio.run(investigate(s, f, body.model_copy(update={"context_digest":"0"*64}), MockProvider()))


def test_abstention_and_insufficient_evidence(selected):
    _, _, packet, _ = selected
    context = packet.preview.context.model_copy(deep=True)
    context.records[:] = [r for r in context.records if r.kind != "tool_execution"]
    draft = validate_output(raw_draft(context), context)
    assert draft.outcome == "abstained" and draft.abstention_reason == "insufficient_evidence"
    assert draft.hypotheses == draft.missing_evidence == draft.experiments == []


def test_provider_mutation_is_rejected_without_mutating_sources(selected):
    s, f, packet, body = selected
    before = (s.model_dump_json(),f.model_dump_json(),packet.preview.model_dump_json())
    class Mutating(MockProvider):
        async def generate(self, context):
            result = await super().generate(context)
            context.records.clear()
            return result
    with pytest.raises(InvalidInvestigation):
        asyncio.run(investigate(s, f, body, Mutating()))
    assert before == (s.model_dump_json(),f.model_dump_json(),packet.preview.model_dump_json())


def test_timeout_and_cancellation(selected, monkeypatch):
    s, f, _, body = selected
    cancelled = []
    class Slow(MockProvider):
        async def generate(self, context):
            try: await asyncio.sleep(10)
            finally: cancelled.append(True)
    monkeypatch.setattr("agentdoctor.investigator.service.EXECUTION_TIMEOUT_S", .001)
    with pytest.raises(TimeoutError): asyncio.run(investigate(s,f,body,Slow()))
    assert cancelled
    async def cancel():
        task = asyncio.create_task(investigate(s,f,body,Slow()))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
    asyncio.run(cancel())


def test_default_disabled_and_explicit_local_mock_configuration(monkeypatch, selected):
    s, f, _, body = selected
    for mode in (None,"disabled","PRIVATE_SENTINEL","mock"):
        if mode is None: monkeypatch.delenv("AGENTDOCTOR_INVESTIGATOR_MODE",raising=False)
        else: monkeypatch.setenv("AGENTDOCTOR_INVESTIGATOR_MODE",mode)
        with TestClient(app) as client:
            cap=client.get("/api/investigator/capabilities")
            assert cap.headers["cache-control"]=="no-store"
            assert cap.json()["generation_available"] is (mode=="mock")
            assert not cap.json()["external_generation_available"]
            assert "PRIVATE_SENTINEL" not in cap.text
            response=client.post(f"/api/sessions/{s.id}/investigator",json=body.model_dump())
            assert response.status_code==(200 if mode=="mock" else 503)
            assert response.headers["cache-control"]=="no-store"
    assert isinstance(provider_for_mode("external"),DisabledProvider)


@pytest.mark.parametrize("failure,status", [("unavailable",503),("malformed",502),("unknown",502),("exception",502),("timeout",504)])
def test_safe_errors_no_fallback(selected, monkeypatch, failure, status):
    s, f, _, body = selected
    class Broken(MockProvider):
        async def generate(self, context):
            if failure=="unavailable": raise ProviderUnavailable("PRIVATE_SENTINEL")
            if failure=="exception": raise RuntimeError("PRIVATE_SENTINEL")
            if failure=="timeout": await asyncio.sleep(1)
            if failure=="unknown":
                data=json.loads(await super().generate(context));data["observed_evidence_refs"]=["R999"]
                return json.dumps(data)
            return "PRIVATE_SENTINEL"
    monkeypatch.setattr("agentdoctor.investigator.service.EXECUTION_TIMEOUT_S", .001)
    with TestClient(app) as client:
        client.app.state.investigator_provider=Broken()
        response=client.post(f"/api/sessions/{s.id}/investigator",json=body.model_dump())
        assert response.status_code==status and "PRIVATE_SENTINEL" not in response.text
        assert response.headers["cache-control"]=="no-store"
        assert "investigation" not in response.json()


def test_api_stale_unknown_and_no_automatic_generation(selected):
    s,f,_,body=selected
    with TestClient(app) as client:
        client.app.state.investigator_provider=MockProvider()
        with patch.object(MockProvider,"generate",side_effect=AssertionError("automatic generation")):
            assert client.get("/api/investigator/capabilities").status_code==200
            assert client.post(f"/api/sessions/{s.id}/investigator/context",json={"finding_id":f.id}).status_code==200
            assert client.get(f"/api/sessions/{s.id}/investigator").status_code==405
            stale=client.post(f"/api/sessions/{s.id}/investigator",json={**body.model_dump(),"context_digest":"0"*64})
            assert stale.status_code==409
        assert client.post(f"/api/sessions/{s.id}/investigator",json={**body.model_dump(),"finding_id":"unknown"}).status_code==404
        invalid=client.post(f"/api/sessions/{s.id}/investigator",json={**body.model_dump(),"prompt":"PRIVATE_SENTINEL"})
        assert invalid.status_code==422 and "PRIVATE_SENTINEL" not in invalid.text


def test_generation_privacy_failure_does_not_call_provider_or_write_data(tmp_path, monkeypatch, selected):
    s,f,_,body=selected
    s.turns[-1].text += "\u200bPRIVATE_SENTINEL"
    path=tmp_path/f"{s.id}.json";path.write_text(s.model_dump_json());before=path.read_bytes()
    monkeypatch.setenv("AGENTDOCTOR_DATA_DIR",str(tmp_path))
    with TestClient(app) as client:
        client.app.state.investigator_provider=MockProvider()
        with patch.object(MockProvider,"generate",side_effect=AssertionError("unsafe provider call")):
            response=client.post(f"/api/sessions/{s.id}/investigator",json=body.model_dump())
        assert response.status_code==422 and "PRIVATE_SENTINEL" not in response.text
        assert str(tmp_path) not in response.text and response.headers["cache-control"]=="no-store"
    assert list(tmp_path.iterdir())==[path] and path.read_bytes()==before


def test_provider_receives_safe_context_only(selected):
    s,f,packet,body=selected
    class Inspect(MockProvider):
        async def generate(self, context):
            text=context.model_dump_json()
            assert s.id not in text and f.id not in text
            assert "agent_instructions" not in text and "original_name" not in text
            assert "root_cause\":" not in text
            assert all(r.trust=="untrusted_session_data" for r in context.records)
            return await super().generate(context)
    asyncio.run(investigate(s,f,body,Inspect()))


def test_all_recorded_results_preserve_diagnostic_and_ml_invariants():
    sessions=[Session.model_validate_json(p.read_text()) for p in sorted(DEFAULT_DATA_DIR.glob("*.json"))]
    before=[s.model_dump_json() for s in sessions]
    fs=[run_detectors(s) for s in sessions];fp=build_fingerprints(sessions)
    with TestClient(app) as client:
        client.app.state.investigator_provider=MockProvider()
        snapshot=client.app.state.ml_snapshot
        old_ml={s.id:client.get(f"/api/sessions/{s.id}/ml-analysis").json() for s in sessions}
        outcomes=[]
        for s,findings in zip(sessions,fs):
            for f in findings:
                preview=client.post(f"/api/sessions/{s.id}/investigator/context",json={"finding_id":f.id}).json()
                response=client.post(f"/api/sessions/{s.id}/investigator",json={"finding_id":f.id,"context_digest":preview["context_digest"]})
                assert response.status_code==200
                result=InvestigatorResult.model_validate(response.json());outcomes.append(result.investigation.outcome)
            assert client.get(f"/api/sessions/{s.id}/findings").json()["findings"]==[f.model_dump(mode="json") for f in findings]
            assert client.get(f"/api/sessions/{s.id}/ml-analysis").json()==old_ml[s.id]
        assert client.app.state.ml_snapshot is snapshot
        assert client.get("/api/fingerprints").json()==fp.model_dump(mode="json")
    assert outcomes.count("hypotheses")==3 and outcomes.count("abstained")==39
    assert [s.model_dump_json() for s in sessions]==before
    assert sum(map(len,fs))==42 and len(fp.fingerprints)==8 and fp.grouped_finding_count==39 and len(fp.ungrouped)==3


def test_mock_fixtures_and_static_capability_copy_are_explicit():
    root=Path(__file__).resolve().parents[2]
    for name in ("investigator-result.mock.json","investigator-abstained.mock.json"):
        result=InvestigatorResult.model_validate_json((root/"contracts/examples"/name).read_text())
        assert result.mode=="mock" and result.requires_review and not result.external_generation_performed
    assert (root/"contracts/examples/investigator-capabilities.json").read_bytes()==(root/"frontend/public/mock/investigator-capabilities.json").read_bytes()
    assert json.loads((root/"frontend/public/mock/investigator-capabilities.json").read_text())["generation_available"] is False
