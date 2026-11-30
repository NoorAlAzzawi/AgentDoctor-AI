"""API contract and independence of experimental telemetry analysis."""

import json
import runpy
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from agentdoctor.api import app
from agentdoctor.anomalies.api_models import MLAnalysisAvailable, MLAnalysisUnavailable
from agentdoctor.anomalies.baseline import OfflineBaseline
from agentdoctor.anomalies.features import extract_features
from agentdoctor.anomalies.service import build_snapshot
from agentdoctor.detectors import run_detectors
from agentdoctor.fingerprints import build_fingerprints
from agentdoctor.ingest import privacy_scan
from agentdoctor.models import Session
from agentdoctor.store import DEFAULT_DATA_DIR


@pytest.fixture
def recorded():
    return [Session.model_validate_json(p.read_text()) for p in sorted(DEFAULT_DATA_DIR.glob("*.json"))]


def test_api_exactly_matches_approved_offline_baseline(recorded):
    baseline = OfflineBaseline({s.id: extract_features(s) for s in recorded})
    rows = baseline.score(baseline.reference)
    before = [s.model_dump_json() for s in recorded]
    findings = [run_detectors(s) for s in recorded]
    fingerprints = build_fingerprints(recorded)
    with TestClient(app) as client:
        # Fitting must not happen in any request.
        with patch.object(OfflineBaseline, "__init__", side_effect=AssertionError("request fitted model")):
            for rank, row in enumerate(rows, 1):
                response = client.get(f"/api/sessions/{row['session_id']}/ml-analysis")
                assert response.status_code == 200
                value = MLAnalysisAvailable.model_validate(response.json())
                assert value.unusualness_score == row["unusualness_score"]
                assert value.reference_rank == rank and value.reference_size == 11
                assert value.reference_digest == baseline.metadata["reference_digest"]
                assert value.scoring_context == "reference_cohort"
                assert len(value.measurements) == 6
                assert len(value.unusual_measurements) == 3
                assert response.json() == client.get(f"/api/sessions/{row['session_id']}/ml-analysis").json()
                assert privacy_scan([response.text]) == []
                for forbidden in ("/Users/", '"text":', "agent_instructions", "root_cause",
                                  "severity", "tool_execution", "source\":", "call_ref"):
                    assert forbidden not in response.text
                for m, raw in zip(value.measurements, row["measurements"]):
                    assert m.value == raw["value"] and m.valid_sample_count == raw["valid_sample_count"]
                example = Path("contracts/examples/by-session") / f"{row['session_id']}.ml-analysis.json"
                assert json.loads(example.read_text()) == response.json()
        assert client.get("/api/sessions/absent/ml-analysis").status_code == 404
        assert client.get(f"/api/sessions/{recorded[0].id}/findings").json()["findings"] == [
            f.model_dump(mode="json") for f in findings[0]]
        assert client.get("/api/fingerprints").json() == fingerprints.model_dump(mode="json")
    assert [s.model_dump_json() for s in recorded] == before
    assert sum(map(len, findings)) == 42
    assert len(fingerprints.fingerprints) == 8 and fingerprints.grouped_finding_count == 39


@pytest.mark.parametrize("case", ["small", "constant", "synthetic", "duplicate"])
def test_unusable_reference_returns_no_score(tmp_path, monkeypatch, recorded, case):
    selected = recorded[:2] if case == "small" else recorded[:3]
    if case == "constant":
        for s in selected:
            s.turns = []
    elif case == "synthetic":
        for s in selected:
            s.source.synthetic = True
    elif case == "duplicate":
        for s in selected:
            s.source.original_name = "same-recording"
    for s in selected:
        (tmp_path / f"{s.id}.json").write_text(s.model_dump_json())
    monkeypatch.setenv("AGENTDOCTOR_DATA_DIR", str(tmp_path))
    with TestClient(app) as client:
        response = client.get(f"/api/sessions/{selected[0].id}/ml-analysis")
        value = MLAnalysisUnavailable.model_validate(response.json())
        assert value.reason == "unusable_reference"
        assert "unusualness_score" not in response.json() and "reference_rank" not in response.json()
        assert str(tmp_path) not in response.text
        assert client.get("/api/sessions").status_code == 200


def test_snapshot_rejects_changed_or_nonreference_session(recorded):
    snapshot = build_snapshot()
    s = recorded[0]
    for turn in s.turns:
        if turn.speaker == "agent":
            turn.metrics.llm_ttft_s = 999
    assert snapshot.get(s).reason == "reference_changed"
    s.id = "new-session"
    assert snapshot.get(s).reason == "not_in_reference"


def test_api_requires_startup_instead_of_fitting_on_demand(recorded):
    with TestClient(app) as client:
        snapshot = app.state.ml_snapshot
        del app.state.ml_snapshot
        try:
            response = client.get(f"/api/sessions/{recorded[0].id}/ml-analysis")
            assert response.json()["reason"] == "not_initialized"
        finally:
            app.state.ml_snapshot = snapshot


def test_contract_generator_is_deterministic_and_existing_outputs_unchanged():
    script = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/build_contract_examples.py"))
    results = []
    def capture(name, data):
        results.append((name, json.dumps(data, indent=2) + "\n"))
    script["generate"].__globals__["write"] = capture
    with TestClient(app) as client:
        script["generate"](client)
        first = list(results)
        results.clear()
        script["generate"](client)
    assert results == first
    for name, data in results:
        assert (Path(__file__).resolve().parents[2] / "contracts" / name).read_text() == data
    root = Path(__file__).resolve().parents[2]
    assert (root / "contracts/types.ts").read_bytes() == (root / "frontend/src/types.ts").read_bytes()
    for p in (root / "contracts/examples/by-session").glob("*.ml-analysis.json"):
        assert p.read_bytes() == (root / "frontend/public/mock" / p.name).read_bytes()
