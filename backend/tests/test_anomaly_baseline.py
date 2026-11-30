"""Offline ML mechanics, provenance and separation from diagnostic semantics."""

import copy
import json
import runpy
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from agentdoctor.anomalies.baseline import CONFIG, OfflineBaseline, UnusableCohort
from agentdoctor.anomalies.features import FEATURE_NAMES, Feature, SessionFeatures, extract_features
from agentdoctor.detectors import DETECTORS, run_detectors
from agentdoctor.fingerprints import build_fingerprints
from agentdoctor.ingest import privacy_scan
from agentdoctor.models import Session
from agentdoctor.store import DEFAULT_DATA_DIR


def vector(values):
    return SessionFeatures("1", tuple(
        Feature(name=name, unit="fraction" if i == 5 else "s", source="test",
                value=value, eligible_count=1, valid_count=int(value is not None),
                missing_count=int(value is None),
                contributing_turn_ids=("t001",) if value is not None else ())
        for i, (name, value) in enumerate(zip(FEATURE_NAMES, values))))


@pytest.fixture
def reference():
    return {"a": vector([1, 2, 3, 4, 5, 0]), "b": vector([2, 3, 4, 5, 6, .1]),
            "c": vector([3, 4, 5, 6, 7, .2]), "d": vector([4, 5, 6, 7, 8, .3])}


def test_repeated_fits_scores_and_order_are_identical(reference):
    before = copy.deepcopy(reference)
    a = OfflineBaseline(reference)
    b = OfflineBaseline(dict(reversed(list(reference.items()))))
    assert a.metadata == b.metadata
    assert a.score(reference) == b.score(reference) == a.score(reference)
    assert a.score(dict(reversed(list(reference.items())))) == a.score(reference)
    assert reference == before
    assert a.estimator.n_features_in_ == 6
    assert a.estimator.get_params() == CONFIG


def test_reference_only_imputation_preserves_missing_export(reference):
    reference["a"] = vector([None, 2, 3, 4, 5, 0])
    baseline = OfflineBaseline(reference)
    before = copy.deepcopy(baseline.metadata)
    rows = {"new": vector([None, 2000, 3000, 4000, 5000, .5])}
    result = baseline.score(rows)[0]
    measurement = result["measurements"][0]
    assert measurement["value"] is None
    assert measurement["model_input"] == 3  # median of 2,3,4, not scoring cohort
    assert measurement["imputed_for_model"]
    assert measurement["valid_sample_count"] == 0
    assert baseline.metadata["reference_imputations"]["a"] == [FEATURE_NAMES[0]]
    assert baseline.metadata == before
    assert result["scoring_context"] == "unseen_session"
    assert all(r["scoring_context"] == "reference_cohort" for r in baseline.score(reference))
    # A second scoring candidate cannot influence the first one's preprocessing.
    joint = {**rows, "other": vector([99999]*5+[1])}
    assert next(r for r in baseline.score(joint) if r["session_id"] == "new") == result


def test_all_missing_and_constant_columns_are_omitted(reference):
    for sid, row in list(reference.items()):
        reference[sid] = vector([row.values[0], None, 2, *row.values[3:]])
    baseline = OfflineBaseline(reference)
    stats = baseline.metadata["reference_statistics"]
    assert stats[1]["omitted_reason"] == "all_missing" and stats[1]["median"] is None
    assert stats[2]["omitted_reason"] == "constant" and stats[2]["mad"] == 0
    assert baseline.estimator.n_features_in_ == 4
    scored = baseline.score({"new": vector([1, 99, 99, 4, 5, 0])})[0]
    assert scored["measurements"][1]["model_input"] is None
    assert not scored["measurements"][1]["used_by_model"]
    assert scored["measurements"][2]["robust_deviation"] is None


@pytest.mark.parametrize("rows", [
    {}, {"a": vector([1]*5+[0])},
    {str(i): vector([None]*6) for i in range(3)},
    {str(i): vector([1]*5+[0]) for i in range(3)},
    {"a": vector([None]*6), "b": vector([1]*5+[0]), "c": vector([2]*5+[.1])},
])
def test_unusable_cohorts_raise_instead_of_manufacturing_scores(rows):
    with pytest.raises(UnusableCohort):
        OfflineBaseline(rows)


def test_unusable_scoring_and_empty_input(reference):
    baseline = OfflineBaseline(reference)
    assert baseline.score({}) == []
    with pytest.raises(ValueError, match="no observed active"):
        baseline.score({"new": vector([None]*6)})
    with pytest.raises(ValueError, match="identity reused"):
        baseline.score({"a": vector([2]*5+[0])})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1])
def test_invalid_numeric_input_rejected(reference, bad):
    reference["a"] = vector([bad, 1, 1, 1, 1, 0])
    with pytest.raises(ValueError, match="Invalid numeric"):
        OfflineBaseline(reference)


def test_feature_version_order_and_share_bounds(reference):
    bad = dict(reference)
    bad["a"] = replace(reference["a"], schema_version="future")
    with pytest.raises(ValueError, match="version or order"):
        OfflineBaseline(bad)
    bad["a"] = replace(reference["a"], features=tuple(reversed(reference["a"].features)))
    with pytest.raises(ValueError, match="version or order"):
        OfflineBaseline(bad)
    bad["a"] = vector([1]*5+[1.1])
    with pytest.raises(ValueError, match="Invalid numeric"):
        OfflineBaseline(bad)


def test_score_sign_and_direction_on_controlled_numeric_data():
    # Mechanical direction test, never a real-session ranking assertion.
    rows = {f"r{i:03}": vector([1 + i/1000]*5+[i/1000]) for i in range(40)}
    baseline = OfflineBaseline(rows)
    candidates = {"central": vector([1.020]*5+[.020]), "distant": vector([100]*5+[1])}
    scores = {r["session_id"]: r["unusualness_score"] for r in baseline.score(candidates)}
    assert scores["distant"] > scores["central"]
    direct = -baseline.estimator.score_samples(np.array([candidates[k].values for k in sorted(candidates)]))
    assert [scores[k] for k in sorted(candidates)] == direct.tolist()


def test_metadata_digest_changes_only_with_reference_numeric_identity(reference):
    a = OfflineBaseline(reference)
    assert a.metadata["reference_size"] == 4
    assert a.metadata["reference_session_ids"] == ["a", "b", "c", "d"]
    assert a.metadata["random_seed"] == 42
    assert a.metadata["dependency_versions"]["scikit-learn"] == "1.8.0"
    assert len(a.metadata["reference_digest"]) == 64
    changed = dict(reference)
    changed["a"] = vector([9, 2, 3, 4, 5, 0])
    assert OfflineBaseline(changed).metadata["reference_digest"] != a.metadata["reference_digest"]
    renamed = {"other" if k == "a" else k: v for k, v in reference.items()}
    b = OfflineBaseline(renamed)
    assert b.metadata["reference_digest"] != a.metadata["reference_digest"]
    # IDs are metadata only: identical numeric row ordering yields identical trees.
    renamed = {"z"+k: v for k, v in reference.items()}
    assert [r["unusualness_score"] for r in OfflineBaseline(renamed).score(renamed)] == [
        r["unusualness_score"] for r in a.score(reference)]


def test_descriptive_measurements_and_zero_mad(reference):
    baseline = OfflineBaseline(reference)
    row = baseline.score({"new": vector([2.5, 100, 4.5, 5.5, 6.5, .15])})[0]
    m = row["measurements"][1]
    assert (m["reference_median"], m["reference_minimum"], m["reference_maximum"]) == (3.5, 2, 5)
    assert m["robust_deviation"] == pytest.approx((100-3.5)/1.4826)
    assert row["unusual_measurements"][0]["feature"] == FEATURE_NAMES[1]
    assert m["valid_sample_count"] == 1 and m["contributing_turn_ids"] == ["t001"]
    # Varying column with zero MAD: do not divide by zero or invent a deviation.
    for i, sid in enumerate(reference):
        reference[sid] = vector([1 if i < 3 else 2, *reference[sid].values[1:]])
    m = OfflineBaseline(reference).score(reference)[0]["measurements"][0]
    assert m["robust_deviation"] is None


def test_recorded_pipeline_preserves_inputs_findings_fingerprints_and_privacy(monkeypatch):
    sessions = [Session.model_validate_json(p.read_text()) for p in sorted(DEFAULT_DATA_DIR.glob("*.json"))]
    before = [s.model_dump_json() for s in sessions]
    findings = [run_detectors(s) for s in sessions]
    fingerprints = build_fingerprints(sessions)
    rows = {s.id: extract_features(s) for s in sessions}
    baseline = OfflineBaseline(rows)
    output = baseline.score(rows)
    assert len(output) == 11 and all(len(r["measurements"]) == 6 for r in output)
    assert not any(baseline.metadata["reference_imputations"].values())
    assert [s.model_dump_json() for s in sessions] == before
    assert [run_detectors(s) for s in sessions] == findings
    assert build_fingerprints(sessions) == fingerprints
    assert not any("anomal" in detector.__name__ for detector in DETECTORS)
    serialized = json.dumps(dict(metadata=baseline.metadata, ranking=output), allow_nan=False)
    assert privacy_scan([serialized]) == []
    for forbidden in ("/Users/", "root_cause", "severity", "confirmed", "tool_execution",
                      "agent_instructions", "recorded-nano-premature-end-call"):
        assert forbidden not in serialized
    assert all(not s.synthetic and not s.source.synthetic for s in sessions)
    assert len({s.source.original_name for s in sessions}) == 11
    # Non-feature fields, including text, cannot enter the numeric matrix/export.
    for s in sessions:
        s.title = s.notes = s.agent_instructions = "PRIVATE_SENTINEL"
        s.events = []
        for t in s.turns:
            t.text = "PRIVATE_SENTINEL"
    other = {s.id: extract_features(s) for s in sessions}
    assert baseline.score(other) == output
    assert "PRIVATE_SENTINEL" not in json.dumps(baseline.score(other))
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    evaluate = runpy.run_path(str(scripts / "evaluate_anomalies.py"))["evaluate"]
    report = evaluate()
    assert report["ranking"] == output
    assert report["metadata"] == baseline.metadata


def test_sensitivity_is_explicit_and_does_not_alter_default(reference):
    baseline = OfflineBaseline(reference)
    before = copy.deepcopy(baseline.metadata)
    alternate = OfflineBaseline(reference, omitted_features=(FEATURE_NAMES[0],))
    assert alternate.metadata["sensitivity_omissions"] == [FEATURE_NAMES[0]]
    assert alternate.estimator.n_features_in_ == 5
    assert baseline.metadata == before and baseline.estimator.n_features_in_ == 6
    with pytest.raises(ValueError, match="Unknown omitted"):
        OfflineBaseline(reference, omitted_features=("extra",))
