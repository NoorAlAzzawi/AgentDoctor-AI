"""Pure, versioned numeric features from normalized turns, never findings.

Metadata/provenance is separate from the ordered numeric vector. Invalid samples
are omitted and explicitly flagged, not imputed. No transcript text is exported.
"""

import math
import re
import statistics
from dataclasses import asdict, dataclass
from typing import Literal

from ..models import Session

FEATURE_VERSION = "1"
# Order is part of version 1. Changes to definitions/order require a new version.
METRIC_FEATURES = (
    ("response_latency_median_s", "agent", "e2e_latency_s"),
    ("llm_ttft_median_s", "agent", "llm_ttft_s"),
    ("tts_ttfb_median_s", "agent", "tts_ttfb_s"),
    ("playback_latency_median_s", "agent", "playback_latency_s"),
    ("transcription_delay_median_s", "user", "transcription_delay_s"),
)
FEATURE_NAMES = tuple(spec[0] for spec in METRIC_FEATURES) + ("interrupted_agent_turn_share",)


@dataclass(frozen=True)
class FeatureIssue:
    turn_id: str
    reason: Literal["nonfinite", "negative"]


@dataclass(frozen=True)
class Feature:
    name: str
    unit: Literal["s", "fraction"]
    source: str
    value: float | None
    eligible_count: int
    valid_count: int
    missing_count: int
    contributing_turn_ids: tuple[str, ...]
    issues: tuple[FeatureIssue, ...] = ()
    # Only the fraction feature has a numerator. All agent turns contribute to
    # its denominator; numerator IDs identify the interrupted subset.
    numerator_count: int | None = None
    numerator_turn_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SessionFeatures:
    schema_version: str
    features: tuple[Feature, ...]

    @property
    def values(self) -> tuple[float | None, ...]:
        """The model-input boundary: six numeric values only, no metadata."""
        return tuple(feature.value for feature in self.features)

    def to_dict(self) -> dict:
        return asdict(self)


def extract_features(session: Session) -> SessionFeatures:
    """Extract from turns in canonical ID order without modifying the Session.

    Cached SessionStats are intentionally unused. Zero is a valid measurement;
    missing/invalid values never become zero. Even-length medians are unrounded.
    Duplicate/non-normalized IDs are rejected because provenance would be unsafe.
    """
    turns = sorted(session.turns, key=lambda turn: turn.id)
    ids = [turn.id for turn in turns]
    if len(ids) != len(set(ids)) or any(not re.fullmatch(r"t[0-9]{3,}", tid) for tid in ids):
        raise ValueError("Feature provenance requires unique normalized turn IDs")
    features = []
    for name, speaker, metric in METRIC_FEATURES:
        eligible = [turn for turn in turns if turn.speaker == speaker]
        values, contributors, issues = [], [], []
        missing = 0
        for turn in eligible:
            value = getattr(turn.metrics, metric)
            if value is None:
                missing += 1
            elif not math.isfinite(value):
                issues.append(FeatureIssue(turn.id, "nonfinite"))
            elif value < 0:
                issues.append(FeatureIssue(turn.id, "negative"))
            else:
                values.append(value)
                contributors.append(turn.id)
        features.append(Feature(
            name=name, unit="s", source=f"{speaker}.metrics.{metric}",
            value=statistics.median(values) if values else None,
            eligible_count=len(eligible), valid_count=len(values), missing_count=missing,
            contributing_turn_ids=tuple(contributors), issues=tuple(issues),
        ))
    agents = [turn for turn in turns if turn.speaker == "agent"]
    interrupted = tuple(turn.id for turn in agents if turn.interrupted)
    features.append(Feature(
        name=FEATURE_NAMES[-1], unit="fraction", source="agent.interrupted",
        value=len(interrupted) / len(agents) if agents else None,
        eligible_count=len(agents), valid_count=len(agents), missing_count=0,
        contributing_turn_ids=tuple(turn.id for turn in agents),
        numerator_count=len(interrupted), numerator_turn_ids=interrupted,
    ))
    return SessionFeatures(schema_version=FEATURE_VERSION, features=tuple(features))
