"""HTTP API. Contract: contracts/API.md (generated schema: contracts/openapi.json)."""

import re
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse

from . import __version__
from .compare import compare_sessions
from .detectors import DETECTORS, run_detectors
from .models import Comparison, Finding, FindingsResponse, FingerprintsResponse, Session, SessionSummary
from .fingerprints import build_fingerprints
from .store import list_sessions, load_session
from .anomalies.api_models import MLAnalysis
from .anomalies.service import build_snapshot, unavailable
from .investigator.models import ContextPreview, PreviewRequest
from .investigator.context import build_context, ContextBoundaryError
from .investigator.redaction import PrivacyBoundaryError
from .investigator.providers import provider_for_mode
from .investigator.routes import router as investigator_router

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ml_snapshot = build_snapshot()
    app.state.investigator_provider = provider_for_mode(os.getenv("AGENTDOCTOR_INVESTIGATOR_MODE", "disabled"))
    yield
    close = getattr(app.state.investigator_provider, "aclose", None)
    if close:
        await close()
    del app.state.ml_snapshot
    del app.state.investigator_provider


app = FastAPI(title="AgentDoctor AI", version=__version__, lifespan=lifespan)
app.include_router(investigator_router)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


@app.exception_handler(RequestValidationError)
async def safe_preview_validation(request: Request, exc: RequestValidationError):
    if request.url.path.endswith(("/investigator/context", "/investigator")):
        return JSONResponse(status_code=422, content={"detail": "Invalid investigator preview request"},
                            headers={"Cache-Control": "no-store"})
    return await request_validation_exception_handler(request, exc)


def _get(session_id: str) -> Session:
    session = load_session(session_id) if _ID.match(session_id) else None
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id!r} not found")
    return session


def _findings(session: Session) -> list[Finding]:
    return run_detectors(session)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "version": __version__, "detectors": [d.__name__ for d in DETECTORS]}


@app.get("/api/sessions", response_model=list[SessionSummary])
def sessions() -> list[SessionSummary]:
    return list_sessions()


@app.get("/api/sessions/{session_id}", response_model=Session)
def session(session_id: str) -> Session:
    return _get(session_id)


@app.get("/api/sessions/{session_id}/findings", response_model=FindingsResponse)
def findings(session_id: str) -> FindingsResponse:
    s = _get(session_id)
    return FindingsResponse(
        session_id=s.id, detectors_run=[d.__name__ for d in DETECTORS], findings=_findings(s)
    )


@app.get("/api/sessions/{session_id}/ml-analysis", response_model=MLAnalysis)
def ml_analysis(session_id: str) -> MLAnalysis:
    s = _get(session_id)
    snapshot = getattr(app.state, "ml_snapshot", None)
    return snapshot.get(s) if snapshot is not None else unavailable(s.id, "not_initialized")


@app.post("/api/sessions/{session_id}/investigator/context", response_model=ContextPreview)
def investigator_context(session_id: str, body: PreviewRequest, request: Request, response: Response) -> ContextPreview:
    headers = {"Cache-Control": "no-store"}
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON content required", headers=headers)
    origin = request.headers.get("origin")
    if origin and origin not in {"http://localhost:5173", "http://127.0.0.1:5173"}:
        raise HTTPException(403, "Origin not allowed", headers=headers)
    try:
        session = _get(session_id)
    except HTTPException:
        raise HTTPException(404, "Session not found", headers=headers) from None
    finding = next((f for f in _findings(session) if f.id == body.finding_id), None)
    if finding is None:
        raise HTTPException(404, "Finding not found in session", headers=headers)
    try:
        preview = build_context(session, finding, body).preview
    except PrivacyBoundaryError:
        raise HTTPException(422, "Outbound privacy projection unavailable", headers=headers) from None
    except ContextBoundaryError:
        raise HTTPException(422, "Bounded evidence context unavailable", headers=headers) from None
    response.headers["Cache-Control"] = "no-store"
    return preview


@app.get("/api/compare", response_model=Comparison)
def compare(a: str, b: str) -> Comparison:
    sa, sb = _get(a), _get(b)
    return compare_sessions(sa, sb, _findings(sa), _findings(sb))


@app.get("/api/fingerprints", response_model=FingerprintsResponse)
def fingerprints() -> FingerprintsResponse:
    return build_fingerprints([_get(s.id) for s in list_sessions()])
