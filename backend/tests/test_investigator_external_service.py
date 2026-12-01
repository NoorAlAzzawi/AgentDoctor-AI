"""Offline external service/security tests; injected MockTransport only."""
import asyncio
import json
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from agentdoctor.api import app
from agentdoctor.investigator.openai_provider import OpenAIProvider
from agentdoctor.investigator.providers import ProviderUnavailable
from agentdoctor.investigator.routes import with_disconnect_cancellation
from agentdoctor.investigator.service import investigate, StaleContext
from agentdoctor.investigator.validation import InvalidInvestigation
from agentdoctor.investigator.context import ContextBoundaryError
from test_investigator_openai import case, draft_for, envelope, DUMMY_KEY


@pytest.mark.parametrize("variant", ["valid","no_origin","bad_origin","bad_host","remote_peer","proxy","forwarded","bad_server","duplicate_origin","duplicate_host"])
def test_loopback_checks_before_dispatch(case, variant):
    calls=[]
    raw=json.dumps(draft_for(case[2].preview.context))
    p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(lambda req:(calls.append(req) or httpx.Response(200,json=envelope(raw)))))
    base="http://127.0.0.1:8000" if variant!="bad_host" else "http://public.invalid"
    peer="127.0.0.1" if variant!="remote_peer" else "203.0.113.8"
    headers=[("Origin","http://127.0.0.1:5173")]
    if variant=="no_origin": headers=[]
    if variant=="bad_origin": headers=[("Origin","http://evil.invalid")]
    if variant=="proxy": headers.append(("X-Forwarded-Host","public.invalid"))
    if variant=="forwarded": headers.append(("Forwarded","for=203.0.113.8"))
    if variant=="duplicate_origin": headers.append(("Origin","http://127.0.0.1:5173"))
    if variant=="duplicate_host": headers.extend([("Host","127.0.0.1:8000"),("Host","public.invalid")])
    if variant=="bad_server": base="http://0.0.0.0:8000"
    with TestClient(app,base_url=base,client=(peer,10000)) as client:
        client.app.state.investigator_provider=p
        cap=client.get("/api/investigator/capabilities")
        assert cap.json()["mode"]=="openai" and DUMMY_KEY not in cap.text
        response=client.post(f"/api/sessions/{case[0].id}/investigator",json=case[3].model_dump(),headers=headers)
        assert response.status_code==(200 if variant=="valid" else 403)
        assert len(calls)==(1 if variant=="valid" else 0)
        assert response.headers["cache-control"]=="no-store"
        assert DUMMY_KEY not in response.text


@pytest.mark.parametrize("failure,status", [("missing",503),("auth",503),("rate",429),("network",502),("timeout",504),("malformed",502),("unknown",502),("claim",502),("refusal",200)])
def test_safe_error_mappings_no_fallback(case, failure, status):
    calls=[];d=draft_for(case[2].preview.context)
    def handle(req):
        calls.append(req)
        if failure=="auth": return httpx.Response(401,text="PRIVATE " + DUMMY_KEY)
        if failure=="rate": return httpx.Response(429,text="PRIVATE")
        if failure=="network": raise httpx.ConnectError(DUMMY_KEY,request=req)
        if failure=="timeout": raise httpx.ReadTimeout(DUMMY_KEY,request=req)
        if failure=="unknown": d["hypotheses"][0]["supporting_refs"]=["R999"]
        if failure=="claim": d["hypotheses"][0]["statement"]="Confirmed root cause."
        data=envelope(json.dumps(d) if failure!="malformed" else "INVALID " + DUMMY_KEY)
        if failure=="refusal": data["output"][0]["content"]=[{"type":"refusal","refusal":DUMMY_KEY}]
        return httpx.Response(200,json=data)
    p=OpenAIProvider(None if failure=="missing" else DUMMY_KEY,transport=httpx.MockTransport(handle))
    with TestClient(app,base_url="http://127.0.0.1:8000",client=("127.0.0.1",12345)) as client:
        client.app.state.investigator_provider=p
        response=client.post(f"/api/sessions/{case[0].id}/investigator",json=case[3].model_dump(),headers={"Origin":"http://localhost:5173"})
        assert response.status_code==status
        assert DUMMY_KEY not in response.text and "PRIVATE" not in response.text
        assert response.headers["cache-control"]=="no-store"
        assert len(calls)==(0 if failure=="missing" else 1)
        if failure=="refusal":
            assert response.json()["status"]=="provider_refused" and response.json()["investigation"] is None
        else: assert "investigation" not in response.json()


def test_external_stale_privacy_and_mutation_rejected(case):
    s,f,packet,body=case
    async def run():
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(lambda _: (_ for _ in ()).throw(AssertionError("must not dispatch"))))
        try:
            with pytest.raises(StaleContext): await investigate(s,f,body.model_copy(update={"context_digest":"0"*64}),p)
            with patch("agentdoctor.investigator.service.build_context",side_effect=ContextBoundaryError()):
                with pytest.raises(ContextBoundaryError): await investigate(s,f,body,p)
        finally: await p.aclose()
        class Mutating:
            mode="openai";available=True
            async def generate(self,context):
                context.records.clear()
                return "{}"
        with pytest.raises(InvalidInvestigation): await investigate(s,f,body,Mutating())
        assert packet.preview.context.records and s.turns
    asyncio.run(run())


def test_disconnect_cancels_backend_http_and_releases_slot(case):
    async def run():
        entered=asyncio.Event();disconnected=asyncio.Event();cancelled=asyncio.Event()
        async def handle(req):
            entered.set()
            try: await asyncio.sleep(10)
            finally: cancelled.set()
        p=OpenAIProvider(DUMMY_KEY,transport=httpx.MockTransport(handle))
        async def receive():
            await disconnected.wait()
            return {"type":"http.disconnect"}
        request=Request({"type":"http","method":"POST","path":"/","headers":[]},receive)
        task=asyncio.create_task(with_disconnect_cancellation(request,p.generate(case[2].preview.context)))
        await entered.wait();disconnected.set()
        with pytest.raises(asyncio.CancelledError): await task
        assert cancelled.is_set() and not p._active and p._total==1
        await p.aclose()
    asyncio.run(run())


def test_completed_operation_does_not_wait_for_disconnect():
    async def run():
        cancelled=asyncio.Event()
        async def receive():
            try: await asyncio.sleep(10)
            finally: cancelled.set()
        async def completed(): return "complete"
        request=Request({"type":"http","method":"POST","path":"/","headers":[]},receive)
        assert await asyncio.wait_for(with_disconnect_cancellation(request,completed()),1)=="complete"
        assert cancelled.is_set()
    asyncio.run(run())


def test_normal_suite_blocks_real_openai_transport():
    async def run():
        async with httpx.AsyncClient(trust_env=False) as client:
            with pytest.raises(AssertionError,match="forbidden"):
                await client.post("https://api.openai.com/v1/responses")
    asyncio.run(run())
