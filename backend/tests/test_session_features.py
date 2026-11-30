"""Feature preparation mechanics and recorded-data boundaries, not ML accuracy."""

import json
import runpy
from pathlib import Path

import pytest

from agentdoctor.anomalies.features import FEATURE_NAMES, METRIC_FEATURES, extract_features
from agentdoctor.models import Session, Turn, TurnMetrics
from agentdoctor.store import DEFAULT_DATA_DIR

REPORT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/report_session_features.py"))


@pytest.fixture
def session():
    s = Session.model_validate_json(next(iter(sorted(DEFAULT_DATA_DIR.glob("*.json")))).read_text())
    s.turns = []
    return s


def turn(index, speaker="agent", interrupted=False, **metrics):
    return Turn(id=f"t{index:03}", index=index, speaker=speaker, text="PRIVATE TEXT",
                start_s=None, end_s=None, committed_s=None, interrupted=interrupted,
                metrics=TurnMetrics(**metrics))


@pytest.mark.parametrize("name,speaker,metric", METRIC_FEATURES)
def test_medians_and_exact_provenance(session, name, speaker, metric):
    other = "user" if speaker == "agent" else "agent"
    session.turns = [turn(4, speaker, **{metric: 4.001}), turn(2, speaker, **{metric: 0}),
                     turn(3, speaker), turn(1, other, **{metric: 100})]
    feature = next(f for f in extract_features(session).features if f.name == name)
    assert feature.value == 2.0005  # even median, no display rounding
    assert feature.unit == "s"
    assert feature.source == f"{speaker}.metrics.{metric}"
    assert (feature.eligible_count, feature.valid_count, feature.missing_count) == (3, 2, 1)
    assert feature.contributing_turn_ids == ("t002", "t004")
    assert feature.issues == ()
    session.turns.append(turn(5, speaker, **{metric: 1}))
    assert next(f for f in extract_features(session).features if f.name == name).value == 1


@pytest.mark.parametrize("name,speaker,metric", METRIC_FEATURES)
def test_invalid_values_explicitly_flagged_not_zeroed(session, name, speaker, metric):
    session.turns = [turn(1, speaker, **{metric: float("nan")}),
                     turn(2, speaker, **{metric: float("inf")}),
                     turn(3, speaker, **{metric: -float("inf")}),
                     turn(4, speaker, **{metric: -0.1}), turn(5, speaker)]
    f = next(f for f in extract_features(session).features if f.name == name)
    assert f.value is None
    assert (f.valid_count, f.eligible_count, f.missing_count) == (0, 5, 1)
    assert [(i.turn_id, i.reason) for i in f.issues] == [
        ("t001", "nonfinite"), ("t002", "nonfinite"), ("t003", "nonfinite"), ("t004", "negative")]
    json.dumps(extract_features(session).to_dict(), allow_nan=False)
    session.turns.append(turn(6, speaker, **{metric: 2.5}))
    f = next(f for f in extract_features(session).features if f.name == name)
    assert f.value == 2.5 and f.valid_count == 1
    assert len(f.issues) == 4 and f.contributing_turn_ids == ("t006",)


def test_fraction_denominator_and_numerator(session):
    session.turns = [turn(3, interrupted=True), turn(2), turn(1, "user", interrupted=True)]
    f = extract_features(session).features[-1]
    assert f.value == 0.5 and f.unit == "fraction"
    assert f.valid_count == f.eligible_count == 2
    assert f.numerator_count == 1 and f.numerator_turn_ids == ("t003",)
    assert f.contributing_turn_ids == ("t002", "t003")
    session.turns[0].interrupted = False
    assert extract_features(session).values[-1] == 0
    session.turns = [turn(1, interrupted=True)]
    assert extract_features(session).values[-1] == 1


def test_empty_and_absent_speaker_are_missing(session):
    result = extract_features(session)
    assert result.values == (None,) * 6
    assert all(f.valid_count == f.eligible_count == f.missing_count == 0 for f in result.features)
    session.turns = [turn(1, "user", transcription_delay_s=0)]
    assert extract_features(session).values == (None, None, None, None, 0, None)


def test_stable_version_order_immutability_and_no_leakage(session):
    session.turns = [turn(2, e2e_latency_s=2), turn(1, e2e_latency_s=0)]
    before = session.model_dump_json()
    result = extract_features(session)
    assert result.schema_version == "1"
    assert tuple(f.name for f in result.features) == FEATURE_NAMES
    assert session.model_dump_json() == before
    assert extract_features(session) == result
    session.turns.reverse()
    assert extract_features(session) == result
    session.id = "PRIVATE ID"
    session.title = session.notes = session.agent_instructions = "PRIVATE META"
    session.events = []  # including tool telemetry cannot affect extraction
    session.stats.e2e_latency.median_s = 999
    session.stats.interrupted_agent_turns = 999
    session.models.llm = "PRIVATE MODEL"
    session.source.original_name = "PRIVATE FILE"
    assert extract_features(session) == result
    export = json.dumps(result.to_dict())
    assert "PRIVATE" not in export
    assert all(v is None or isinstance(v, (int, float)) for v in result.values)


@pytest.mark.parametrize("bad_ids", [("t001", "t001"), ("/private/path", "t002")])
def test_unsafe_or_ambiguous_provenance_rejected(session, bad_ids):
    session.turns = [turn(1), turn(2)]
    for t, tid in zip(session.turns, bad_ids):
        t.id = tid
    with pytest.raises(ValueError, match="unique normalized turn IDs"):
        extract_features(session)


def test_recorded_report_only_application_store_and_valid_provenance():
    rows = REPORT["recorded_report"]()
    assert len(rows) == 11
    assert [r["session_id"] for r in rows] == [p.stem for p in sorted(DEFAULT_DATA_DIR.glob("*.json"))]
    assert rows == REPORT["recorded_report"]()
    for row in rows:
        s = Session.model_validate_json((DEFAULT_DATA_DIR / f"{row['session_id']}.json").read_text())
        assert not s.synthetic and not s.source.synthetic
        assert row["extraction"] == extract_features(s).to_dict()
        for f in row["extraction"]["features"]:
            assert f["eligible_count"] == f["valid_count"] + f["missing_count"] + len(f["issues"])
            assert len(f["contributing_turn_ids"]) == f["valid_count"]
            assert set(f["contributing_turn_ids"]) <= {t.id for t in s.turns}
    text = json.dumps(rows, allow_nan=False)
    assert "recorded-nano-premature-end-call" not in text
    for forbidden in ("/Users/", "PRIVATE", "arguments", "agent_instructions", "root_cause", "tool_execution"):
        assert forbidden not in text


@pytest.mark.parametrize("case", ["synthetic", "source_synthetic", "duplicate_source", "duplicate_id"])
def test_report_rejects_synthetic_or_duplicate_reference_entries(tmp_path, monkeypatch, session, case):
    second = session.model_copy(deep=True)
    second.id = "distinct"
    second.source.original_name = "distinct-recording"
    if case == "synthetic":
        second.synthetic = True
    elif case == "source_synthetic":
        second.source.synthetic = True
    elif case == "duplicate_source":
        second.source.original_name = session.source.original_name
    else:
        second.id = session.id
    (tmp_path / "a.json").write_text(session.model_dump_json())
    (tmp_path / "b.json").write_text(second.model_dump_json())
    # Substitute the test store only; production report always reads DEFAULT_DATA_DIR.
    monkeypatch.setitem(REPORT["recorded_report"].__globals__, "DEFAULT_DATA_DIR", tmp_path)
    with pytest.raises(ValueError, match="cannot include"):
        REPORT["recorded_report"]()
