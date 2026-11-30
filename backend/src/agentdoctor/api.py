"""HTTP API. Contract: contracts/API.md (generated schema: contracts/openapi.json)."""

import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from . import __version__
from .compare import compare_sessions
from .detectors import DETECTORS, run_detectors
from .models import Comparison, Finding, FindingsResponse, FingerprintsResponse, Session, SessionSummary
from .fingerprints import build_fingerprints
from .store import list_sessions, load_session
from .anomalies.api_models import MLAnalysis
from .anomalies.service import build_snapshot, unavailable

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ml_snapshot = build_snapshot()
    yield
    del app.state.ml_snapshot


app = FastAPI(title="AgentDoctor AI", version=__version__, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["GET"],
    allow_headers=["*"],
)

_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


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


@app.get("/api/compare", response_model=Comparison)
def compare(a: str, b: str) -> Comparison:
    sa, sb = _get(a), _get(b)
    return compare_sessions(sa, sb, _findings(sa), _findings(sb))


@app.get("/api/fingerprints", response_model=FingerprintsResponse)
def fingerprints() -> FingerprintsResponse:
    return build_fingerprints([_get(s.id) for s in list_sessions()])
