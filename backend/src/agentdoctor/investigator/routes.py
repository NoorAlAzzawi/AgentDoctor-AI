"""Explicit local generation only; no generation via GET or preview."""

import re
import asyncio
import ipaddress

from fastapi import APIRouter, HTTPException, Request, Response

from ..detectors import run_detectors
from ..store import load_session
from .context import ContextBoundaryError
from .output_models import GenerationRequest, InvestigatorCapabilities, InvestigatorResult
from .providers import DisabledProvider, ProviderUnavailable
from .redaction import PrivacyBoundaryError
from .service import StaleContext, capabilities, investigate
from .validation import InvalidInvestigation
from .external_models import ExternalCapabilities, ExternalResult
from .openai_provider import ExternalFailure, ExternalRateLimit

router = APIRouter()
HEADERS = {"Cache-Control": "no-store"}


def active_provider(request: Request):
    return getattr(request.app.state, "investigator_provider", DisabledProvider())


@router.get("/api/investigator/capabilities", response_model=InvestigatorCapabilities | ExternalCapabilities)
def investigator_capabilities(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return capabilities(active_provider(request))


def require_local_external(request: Request):
    """Local CLI binds 127.0.0.1. CORS alone is not authorization.

    Reject proxy/tunnel indicators, duplicate origin/host headers and nonlocal
    peers/targets. This is a local development boundary, not public auth.
    """
    try:
        origins = request.headers.getlist("origin")
        hosts = request.headers.getlist("host")
        if len(origins) != 1 or origins[0] not in ("http://localhost:5173", "http://127.0.0.1:5173"):
            raise ValueError()
        if len(hosts) != 1 or request.url.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError()
        if not request.client or not ipaddress.ip_address(request.client.host).is_loopback:
            raise ValueError()
        server = request.scope.get("server")
        if not server or server[0] not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError()
        if any(k.lower() in ("forwarded", "via") or k.lower().startswith("x-forwarded-") for k in request.headers):
            raise ValueError()
    except ValueError:
        raise HTTPException(403, "External investigator requires the local application", headers=HEADERS) from None


async def with_disconnect_cancellation(request: Request, operation):
    async def disconnected():
        # FastAPI has consumed the JSON body before entering this route. Await
        # the next ASGI message directly; avoid polling/cancel-scope races.
        while True:
            message = await request.receive()
            if message["type"] == "http.disconnect":
                return
            await asyncio.sleep(.01)
    work = asyncio.create_task(operation)
    monitor = asyncio.create_task(disconnected())
    try:
        done, _ = await asyncio.wait((work, monitor), return_when=asyncio.FIRST_COMPLETED)
        if monitor in done:
            raise asyncio.CancelledError()
        return await work
    finally:
        for task in (work, monitor):
            if not task.done():
                task.cancel()
        await asyncio.gather(work, monitor, return_exceptions=True)


@router.post("/api/sessions/{session_id}/investigator", response_model=InvestigatorResult | ExternalResult)
async def generate_investigation(session_id: str, body: GenerationRequest, request: Request, response: Response):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON content required", headers=HEADERS)
    if request.headers.get("origin") not in (None, "http://localhost:5173", "http://127.0.0.1:5173"):
        raise HTTPException(403, "Origin not allowed", headers=HEADERS)
    provider = active_provider(request)
    if provider.mode == "openai":
        require_local_external(request)
    session = load_session(session_id) if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id) else None
    if session is None:
        raise HTTPException(404, "Session not found", headers=HEADERS)
    finding = next((f for f in run_detectors(session) if f.id == body.finding_id), None)
    if finding is None:
        raise HTTPException(404, "Finding not found in session", headers=HEADERS)
    try:
        operation = investigate(session, finding, body, provider)
        result = await with_disconnect_cancellation(request, operation) if provider.mode == "openai" else await operation
    except StaleContext:
        raise HTTPException(409, "Context changed; preview context again", headers=HEADERS) from None
    except ProviderUnavailable:
        raise HTTPException(503, "Investigator generation is unavailable", headers=HEADERS) from None
    except ExternalRateLimit:
        raise HTTPException(429, "Investigator generation is temporarily limited", headers={**HEADERS, "Retry-After": "60"}) from None
    except ExternalFailure:
        raise HTTPException(502, "Investigator provider request failed", headers=HEADERS) from None
    except TimeoutError:
        raise HTTPException(504, "Investigator request timed out; provider completion is unknown", headers=HEADERS) from None
    except (PrivacyBoundaryError, ContextBoundaryError):
        raise HTTPException(422, "Safe investigator context unavailable", headers=HEADERS) from None
    except InvalidInvestigation:
        raise HTTPException(502, "Investigator output rejected", headers=HEADERS) from None
    except Exception:
        raise HTTPException(502, "Investigator request failed", headers=HEADERS) from None
    response.headers["Cache-Control"] = "no-store"
    return result
