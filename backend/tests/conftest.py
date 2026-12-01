"""Normal suites cannot dispatch paid OpenAI requests or enable it implicitly."""

import httpx
import pytest


@pytest.fixture(autouse=True)
def offline_investigator(monkeypatch):
    monkeypatch.setenv("AGENTDOCTOR_INVESTIGATOR_MODE", "disabled")
    original = httpx.AsyncHTTPTransport.handle_async_request

    async def guarded(transport, request):
        if request.url.host == "api.openai.com":
            raise AssertionError("Real OpenAI HTTP is forbidden in the normal suite; use MockTransport")
        return await original(transport, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", guarded)
