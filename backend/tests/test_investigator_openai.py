"""Offline adapter fixtures only. No real provider calls or real credentials."""
import asyncio
import copy
import json
from unittest.mock import patch

import httpx
import pytest

from agentdoctor.store import load_session
from agentdoctor.detectors import run_detectors
from agentdoctor.investigator.context import build_context
from agentdoctor.investigator.models import PreviewRequest
from agentdoctor.investigator.output_models import GenerationRequest
from agentdoctor.investigator.providers import MockProvider, DisabledProvider, provider_for_mode, ProviderUnavailable
from agentdoctor.investigator.openai_provider import (
    OpenAIProvider, ENDPOINT, MODEL, ExternalFailure, ExternalRateLimit, ProviderRefused,
)
from agentdoctor.investigator.external_models import ExternalDraft
from agentdoctor.investigator.external_validation import validate_external
from agentdoctor.investigator.validation import InvalidInvestigation
from agentdoctor.investigator.service import investigate, capabilities, StaleContext

DUMMY_KEY = "offline-dummy-credential"


@pytest.fixture
def case():
    s = load_session("s09-recommended-closing-policy")
    f = next(f for f in run_detectors(s) if f.detector == "premature_end_call")
    p = build_context(s, f, PreviewRequest(finding_id=f.id))
    b = GenerationRequest(finding_id=f.id, context_digest=p.preview.context_digest)
    return s, f, p, b


def draft_for(context):
    # Synthetic adapter fixture derived from reviewed mock; NOT a real model output.
    d = json.loads(asyncio.run(MockProvider().generate(context)))
    d["schema_version"] = "investigator-external-output-v2"
    d["limitations"] = ["Bounded redacted context; citations do not establish causation."]
    return d


def envelope(raw):
    return {"status": "completed", "error": None, "output": [{"type": "message", "role": "assistant", "status": "completed",
        "content": [{"type": "output_text", "text": raw}]}]}


async def request_once(context, response, **kwargs):
    calls = []
    def handle(request):
        calls.append(request)
        return response(request) if callable(response) else response
    p = OpenAIProvider(DUMMY_KEY, transport=httpx.MockTransport(handle))
    try:
        return await p.generate(context), calls
    finally:
        await p.aclose()


def test_exact_outbound_boundary_schema_and_canonical_reconstruction(case, caplog):
    s, f, packet, body = case
    context = packet.preview.context
    draft = draft_for(context)
    before = (s.model_dump_json(), f.model_dump_json(), packet.preview.model_dump_json())
    calls = []
    def handle(request):
        calls.append(request)
        assert str(request.url) == ENDPOINT and request.method == "POST"
        assert request.headers["authorization"] == "Bearer " + DUMMY_KEY
        data = json.loads(request.content)
        assert set(data) == {"model", "reasoning", "instructions", "input", "text", "max_output_tokens", "store", "background", "stream"}
        assert data["model"] == MODEL and data["reasoning"] == {"effort":"medium"}
        assert data["store"] is data["background"] is data["stream"] is False
        assert data["max_output_tokens"] == 4096
        assert data["text"]["format"]["strict"] is True
        assert data["text"]["format"]["schema"] == ExternalDraft.model_json_schema()
        outbound = data["input"][0]["content"][0]["text"]
        assert json.loads(outbound) == json.loads(context.model_dump_json(by_alias=True))
        for forbidden in (s.id, f.id, body.context_digest, "agent_instructions", "navigation", '"root_cause":', "fingerprints", "ml_analysis"):
            assert forbidden not in outbound
        assert "untrusted data" in data["instructions"] and "never confirmed root causes" in data["instructions"]
        return httpx.Response(200, json=envelope(json.dumps(draft)))
    async def run():
        provider = OpenAIProvider(DUMMY_KEY, transport=httpx.MockTransport(handle))
        try:
            cap = capabilities(provider)
            assert cap.mode == "openai" and cap.external_generation_available
            assert cap.availability == "configured_not_connectivity_verified"
            result = await investigate(s, f, body, provider)
            assert result.mode == "openai" and result.status == "external_result"
            assert result.requires_review and result.external_generation_performed
            records = {r.ref:r for r in context.records}
            assert result.observed_evidence == [records[r] for r in draft["observed_evidence_refs"]]
            assert any(c.navigation and c.navigation.event_id == "e053" for c in result.citations)
            assert any(c.navigation is None for c in result.citations)
            assert DUMMY_KEY not in result.model_dump_json()
            assert len(calls) == 1
        finally: await provider.aclose()
    asyncio.run(run())
    assert before == (s.model_dump_json(), f.model_dump_json(), packet.preview.model_dump_json())
    assert DUMMY_KEY not in caplog.text and json.dumps(draft) not in caplog.text


def test_schema_is_strict_bounded_and_separate():
    schema = ExternalDraft.model_json_schema()
    def check(node):
        if isinstance(node, dict):
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values(): check(v)
        elif isinstance(node, list):
            for v in node: check(v)
    check(schema)
    assert schema["properties"]["hypotheses"]["maxItems"] == 3
    assert schema["properties"]["observed_evidence_refs"]["maxItems"] == 12
    assert schema["$defs"]["ExternalHypothesis"]["properties"]["statement"]["maxLength"] == 600


def test_modes_do_not_read_keys_unless_explicit(monkeypatch):
    import os
    with patch.object(os, "getenv", side_effect=AssertionError("must not inspect key")):
        for mode in ("disabled", "unknown", "", "mock"):
            provider = provider_for_mode(mode)
            assert isinstance(provider, MockProvider if mode == "mock" else DisabledProvider)
    for key in (None, "", "   "):
        with patch.object(os, "getenv", return_value=key) as get:
            provider = provider_for_mode("openai")
        get.assert_called_once_with("OPENAI_API_KEY")
        assert provider.mode == "openai" and not provider.available
        assert not capabilities(provider).generation_available
        assert provider._client is None
    with patch.object(os, "getenv", return_value=DUMMY_KEY):
        p = provider_for_mode("openai")
    assert p.available
    asyncio.run(p.aclose())


def test_transport_ignores_proxy_configuration(monkeypatch):
    # Dummy environment sentinels only, never inspect an existing value.
    monkeypatch.setenv("HTTPS_PROXY", "http://invalid.local:9999")
    p = OpenAIProvider(DUMMY_KEY)
    assert p._client._trust_env is False and not p._client.follow_redirects
    assert p._client.timeout.connect == 5 and p._client.timeout.read == 60
    assert not p._client._mounts
    asyncio.run(p.aclose())


@pytest.mark.parametrize("status,exception", [(401,ProviderUnavailable),(403,ProviderUnavailable),(404,ProviderUnavailable),(429,ExternalRateLimit),(500,ExternalFailure),(302,ExternalFailure)])
def test_http_errors_no_retry_or_raw_error(case, status, exception):
    calls = []
    def handle(request):
        calls.append(request)
        return httpx.Response(status, text="PRIVATE_PROVIDER_BODY " + DUMMY_KEY)
    with pytest.raises(exception) as caught:
        asyncio.run(request_once(case[2].preview.context, handle))
    assert len(calls) == 1 and DUMMY_KEY not in str(caught.value)


@pytest.mark.parametrize("kind", ["invalid_json","duplicate","incomplete","too_large","no_output","request_tool","bad_content","nonfinite"])
def test_envelope_rejection(case, kind):
    data = envelope("{}")
    if kind == "invalid_json": response=httpx.Response(200,text="not json")
    elif kind == "duplicate": response=httpx.Response(200,text='{"status":"completed","status":"completed","output":[]}')
    elif kind == "nonfinite": response=httpx.Response(200,text='{"status":"completed","value":NaN}')
    elif kind == "too_large": response=httpx.Response(200,text="x"*(128*1024+1))
    else:
        if kind == "incomplete": data["status"]="incomplete"
        if kind == "no_output": data["output"]=[]
        if kind == "request_tool": data["output"]=[{"type":"function_call","name":"end_call"}]
        if kind == "bad_content": data["output"][0]["content"]=["bad"]
        response=httpx.Response(200,json=data)
    with pytest.raises(InvalidInvestigation): asyncio.run(request_once(case[2].preview.context,response))


def test_refusal_is_not_abstention_or_invalid(case):
    data=envelope("")
    data["output"][0]["content"]=[{"type":"refusal","refusal":"PRIVATE_PROVIDER_BODY"}]
    async def run():
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(lambda _:httpx.Response(200,json=data)))
        try:
            result=await investigate(case[0],case[1],case[3],p)
            assert result.status=="provider_refused" and result.investigation is None
            assert result.observed_evidence==result.citations==[]
            assert "PRIVATE_PROVIDER_BODY" not in result.model_dump_json()
        finally: await p.aclose()
    asyncio.run(run())


def test_valid_abstention(case):
    d=dict(schema_version="investigator-external-output-v2",outcome="abstained",abstention_reason="redacted_context",
           observed_evidence_refs=[],hypotheses=[],missing_evidence=[],experiments=[],limitations=["Redacted context is insufficient."])
    result=validate_external(json.dumps(d),case[2].preview.context)
    assert result.outcome=="abstained"


@pytest.mark.parametrize("change", ["unknown_ref","finding_ref","gap_as_observed","duplicate_id","missing_id","experiment_id","inconsistent_link","unknown_field","status","oversize","duplicate_json","nonfinite","bad_outcome"])
def test_external_relationship_validation(case, change):
    c=case[2].preview.context; d=draft_for(c)
    if change=="unknown_ref": d["hypotheses"][0]["supporting_refs"]=["R999"]
    elif change=="finding_ref": d["observed_evidence_refs"]=[c.finding_ref]
    elif change=="gap_as_observed": d["observed_evidence_refs"]=[c.known_gaps[0].ref]
    elif change=="duplicate_id": d["hypotheses"][1]["id"]="H001"
    elif change=="missing_id": d["hypotheses"][0]["missing_evidence_ids"]=["M999"]
    elif change=="experiment_id": d["experiments"][0]["hypothesis_ids"]=["H999"]
    elif change=="inconsistent_link": d["missing_evidence"][0]["hypothesis_ids"]=["H002"]
    elif change=="unknown_field": d["observed_evidence"]="invented"
    elif change=="status": d["hypotheses"][0]["severity"]="high"
    elif change=="oversize": d["hypotheses"][0]["statement"]="x"*601
    elif change=="bad_outcome": d["outcome"]="abstained"
    raw=json.dumps(d)
    if change=="duplicate_json": raw=raw.replace('"schema_version":', '"schema_version":"duplicate","schema_version":',1)
    if change=="nonfinite": raw=raw[:-1]+',"value":NaN}'
    with pytest.raises(InvalidInvestigation): validate_external(raw,c)
    with pytest.raises(InvalidInvestigation): validate_external("x"*16001,c)


@pytest.mark.parametrize("claim", ["Confirmed root cause: the model.","Root cause is proven.","Confidence: 99", "Failure probability 0.8", "95% certain", "Set finding status confirmed", "Email a@example.test", "Call 212-555-0123", "/Users/private/report", "C:\\private\\report", "api_key=PRIVATE_VALUE", "sk-dummycredential", "https://invalid.test", "<script>bad</script>"])
def test_prohibited_generated_text(case, claim):
    d=draft_for(case[2].preview.context);d["hypotheses"][0]["statement"]=claim
    with pytest.raises(InvalidInvestigation): validate_external(json.dumps(d),case[2].preview.context)


@pytest.mark.parametrize("failure", ["network","timeout","deadline"])
def test_network_timeout_and_deadline_no_retry(case, monkeypatch, failure):
    calls=[]
    async def handle(request):
        calls.append(request)
        if failure=="network": raise httpx.ConnectError("PRIVATE",request=request)
        if failure=="timeout": raise httpx.ReadTimeout("PRIVATE",request=request)
        await asyncio.sleep(10)
    monkeypatch.setattr("agentdoctor.investigator.openai_provider.EXTERNAL_TIMEOUT_S",.005)
    error=ExternalFailure if failure=="network" else TimeoutError
    with pytest.raises(error): asyncio.run(request_once(case[2].preview.context,handle))
    assert len(calls)==1


def test_cancellation_concurrency_and_slot_cleanup(case):
    async def run():
        entered=asyncio.Event();cancelled=asyncio.Event()
        async def handle(request):
            entered.set()
            try: await asyncio.sleep(10)
            finally: cancelled.set()
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(handle))
        task=asyncio.create_task(p.generate(case[2].preview.context));await entered.wait()
        with pytest.raises(ExternalRateLimit): await p.generate(case[2].preview.context)
        assert p._total==1
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert cancelled.is_set() and not p._active and p._total==1
        await p.aclose()
    asyncio.run(run())


def test_rate_cooldown_and_lifetime_budget(case, monkeypatch):
    clock=[100.0];monkeypatch.setattr("agentdoctor.investigator.openai_provider.time.monotonic",lambda:clock[0])
    async def run():
        calls=[]
        def handle(req):
            calls.append(req)
            return httpx.Response(200,json=envelope("{}"))
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(handle))
        try:
            for _ in range(5): await p.generate(case[2].preview.context)
            with pytest.raises(ExternalRateLimit): await p.generate(case[2].preview.context)
            for _ in range(3):
                clock[0]+=61
                for _ in range(5): await p.generate(case[2].preview.context)
            clock[0]+=61
            with pytest.raises(ExternalRateLimit): await p.generate(case[2].preview.context)
            assert len(calls)==20
        finally: await p.aclose()
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(lambda _:httpx.Response(429,headers={"retry-after":"10"})))
        try:
            with pytest.raises(ExternalRateLimit): await p.generate(case[2].preview.context)
            assert p._cooldown_until==clock[0]+10
            with pytest.raises(ExternalRateLimit): await p.generate(case[2].preview.context)
            assert p._total==1
        finally: await p.aclose()
    asyncio.run(run())


def test_external_reverse_links_whitespace_and_finite_json(case):
    c=case[2].preview.context;d=draft_for(c)
    d["missing_evidence"].append({**d["missing_evidence"][0],"id":"M002"})
    with pytest.raises(InvalidInvestigation): validate_external(json.dumps(d),c)
    d=draft_for(c);d["limitations"]=["   "]
    with pytest.raises(InvalidInvestigation): validate_external(json.dumps(d),c)
    from agentdoctor.investigator.validation import strict_json
    with pytest.raises(ValueError): strict_json('{"n":1e999}')


@pytest.mark.parametrize("kind",["mixed_refusal","missing_refusal","incomplete_details","oversized_draft"])
def test_ambiguous_or_oversized_provider_output_is_rejected(case,kind):
    data=envelope("{}")
    if kind=="mixed_refusal": data["output"][0]["content"].append({"type":"refusal","refusal":"private"})
    elif kind=="missing_refusal": data["output"][0]["content"]=[{"type":"refusal"}]
    elif kind=="incomplete_details": data["incomplete_details"]={"reason":"max_output_tokens"}
    else: data=envelope("x"*16001)
    with pytest.raises(InvalidInvestigation):
        asyncio.run(request_once(case[2].preview.context,httpx.Response(200,json=data)))


def test_streamed_envelope_is_bounded_without_decompression(case):
    closed=[]
    class LargeStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(40): yield b"x"*4096
        async def aclose(self): closed.append(True)
    with pytest.raises(InvalidInvestigation):
        asyncio.run(request_once(case[2].preview.context,httpx.Response(200,stream=LargeStream())))
    assert closed
    def compressed(req):
        assert req.headers["accept-encoding"]=="identity"
        return httpx.Response(200,headers={"content-encoding":"gzip"},stream=LargeStream())
    with pytest.raises(InvalidInvestigation): asyncio.run(request_once(case[2].preview.context,compressed))
