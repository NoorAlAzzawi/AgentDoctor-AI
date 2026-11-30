"""Public ML telemetry DTOs, deliberately separate from Finding."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

FeatureName = Literal[
    "response_latency_median_s", "llm_ttft_median_s", "tts_ttfb_median_s",
    "playback_latency_median_s", "transcription_delay_median_s", "interrupted_agent_turn_share",
]


class MLMeasurement(BaseModel):
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)
    feature: FeatureName
    unit: Literal["s", "fraction"]
    value: float | None
    reference_median: float | None
    reference_minimum: float | None
    reference_maximum: float | None
    robust_deviation: float | None
    valid_sample_count: int
    eligible_sample_count: int
    invalid_sample_count: int
    used_by_model: bool
    imputed_for_model: bool


class MLAnalysisAvailable(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    status: Literal["available"] = "available"
    session_id: str
    experimental: Literal[True] = True
    feature_schema_version: str
    config_version: str
    model_type: Literal["IsolationForest"] = "IsolationForest"
    unusualness_score: float
    reference_rank: int
    reference_size: int
    reference_digest: str
    scoring_context: Literal["reference_cohort"] = "reference_cohort"
    dependency_versions: dict[str, str]
    measurements: list[MLMeasurement]
    unusual_measurements: list[MLMeasurement]
    caveats: list[str]


class MLAnalysisUnavailable(BaseModel):
    status: Literal["unavailable"] = "unavailable"
    session_id: str
    experimental: Literal[True] = True
    reason: Literal["unusable_reference", "not_in_reference", "reference_changed", "not_initialized"]
    message: str
    caveats: list[str]


MLAnalysis = MLAnalysisAvailable | MLAnalysisUnavailable
