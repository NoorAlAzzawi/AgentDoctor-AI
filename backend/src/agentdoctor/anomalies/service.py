"""Build one in-memory startup snapshot; requests never fit or tune a model."""

from dataclasses import dataclass, field

from .api_models import MLAnalysis, MLAnalysisAvailable, MLAnalysisUnavailable, MLMeasurement
from .baseline import OfflineBaseline
from .features import SessionFeatures, extract_features
from ..models import Session
from ..store import data_dir

CAVEATS = [
    "Experimental behavioral deviation relative to the current recorded reference cohort; not a probability of failure.",
    "A high unusualness score does not establish that a failure occurred. Deterministic findings remain the source of truth for observed failures.",
    "This is reference-cohort scoring, not held-out evaluation. Rankings may change as the reference cohort changes.",
    "The cohort is small; repeated/shared scripts are not independent trials. Pipeline and role confounds remain.",
    "Measurements describe marginal deviations, not causal explanations or exact model attribution. Recording/commitment artifacts can affect timings.",
    "Interpret measurements alongside valid/eligible sample counts; short sessions provide weak support. Missing samples are not zero.",
    "Robust deviation is (value - reference median) / (1.4826 × MAD); undefined for missing values or zero MAD.",
    "The reference snapshot is fixed at API startup; restart after changing application session data.",
]


def unavailable(session_id: str, reason="unusable_reference") -> MLAnalysisUnavailable:
    return MLAnalysisUnavailable(session_id=session_id, reason=reason,
                                 message="ML behavioral analysis is unavailable for this reference snapshot.",
                                 caveats=CAVEATS)


@dataclass
class AnalysisSnapshot:
    responses: dict[str, MLAnalysisAvailable] = field(default_factory=dict)
    reference: dict[str, SessionFeatures] = field(default_factory=dict)
    usable: bool = False

    def get(self, session: Session) -> MLAnalysis:
        if not self.usable:
            return unavailable(session.id)
        if session.id not in self.responses or session.synthetic or session.source.synthetic:
            return unavailable(session.id, "not_in_reference")
        try:
            if extract_features(session) != self.reference[session.id]:
                return unavailable(session.id, "reference_changed")
        except ValueError:
            return unavailable(session.id, "reference_changed")
        return self.responses[session.id]


def build_snapshot() -> AnalysisSnapshot:
    """Application store only; never walk fixtures or expose source payloads."""
    try:
        sessions = [Session.model_validate_json(p.read_text()) for p in sorted(data_dir().glob("*.json"))]
        recorded = [s for s in sessions if not (s.synthetic or s.source.synthetic)]
        if (len({s.id for s in recorded}) != len(recorded)
                or len({s.source.original_name for s in recorded}) != len(recorded)):
            return AnalysisSnapshot()
        reference = {s.id: extract_features(s) for s in recorded}
        baseline = OfflineBaseline(reference)
        responses = {}
        for rank, row in enumerate(baseline.score(reference), 1):
            meta = baseline.metadata
            responses[row["session_id"]] = MLAnalysisAvailable(
                session_id=row["session_id"], feature_schema_version=meta["feature_schema_version"],
                config_version=meta["config_version"], unusualness_score=row["unusualness_score"],
                reference_rank=rank, reference_size=meta["reference_size"],
                reference_digest=meta["reference_digest"], dependency_versions=meta["dependency_versions"],
                measurements=[MLMeasurement.model_validate(m) for m in row["measurements"]],
                unusual_measurements=[MLMeasurement.model_validate(m) for m in row["unusual_measurements"]],
                caveats=CAVEATS,
            )
        return AnalysisSnapshot(responses=responses, reference=reference, usable=True)
    except (ValueError, OSError):
        # No exception payload, private path or fabricated score reaches the API.
        return AnalysisSnapshot()
