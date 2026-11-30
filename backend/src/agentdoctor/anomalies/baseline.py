"""Offline exploratory telemetry scoring. Never returns diagnostic Findings.

Only SessionFeatures.values enters the estimator. IDs are bookkeeping metadata.
No persistence, network calls, automatic thresholds or diagnostic labels.
"""

import hashlib
import json
import math
import re
import statistics
from collections.abc import Mapping

import numpy as np
import scipy
import sklearn
from sklearn.ensemble import IsolationForest

from .features import FEATURE_NAMES, FEATURE_VERSION, SessionFeatures

CONFIG_VERSION = "iforest-raw-median-v1"
CONFIG = dict(n_estimators=100, max_samples="auto", contamination="auto",
              max_features=1.0, bootstrap=False, n_jobs=1, random_state=42,
              verbose=0, warm_start=False)


class UnusableCohort(ValueError):
    """No defensible numeric baseline can be fitted; no fallback scores."""


def _matrix(rows: Mapping[str, SessionFeatures]):
    ids = sorted(rows)
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", sid) for sid in ids):
        raise ValueError("Expected normalized session identifiers")
    values = []
    for sid in ids:
        row = rows[sid]
        if row.schema_version != FEATURE_VERSION or tuple(f.name for f in row.features) != FEATURE_NAMES:
            raise ValueError("Feature version or order mismatch")
        for i, value in enumerate(row.values):
            if value is not None and (not math.isfinite(value) or value < 0 or
                                      (i == 5 and value > 1)):
                raise ValueError("Invalid numeric feature; use the feature extractor")
        values.append([np.nan if value is None else value for value in row.values])
    return ids, np.asarray(values, dtype=float).reshape(len(ids), len(FEATURE_NAMES))


class OfflineBaseline:
    """Fixed-reference estimator; score() never refits preprocessing or trees.

    Omission is available only for explicitly marked feature-ablation experiments.
    The default baseline uses all six approved features, subject to availability.
    """

    def __init__(self, reference: Mapping[str, SessionFeatures], *, omitted_features=()):
        ids, raw = _matrix(reference)
        if len(ids) < 3:
            raise UnusableCohort("At least three reference sessions required; still exploratory")
        if set(omitted_features) - set(FEATURE_NAMES):
            raise ValueError("Unknown omitted feature")
        self.reference = dict(reference)
        self.reference_stats = []
        self.active = []
        self.fill = []
        for i, name in enumerate(FEATURE_NAMES):
            observed = raw[:, i][~np.isnan(raw[:, i])].tolist()
            median = statistics.median(observed) if observed else None
            mad = statistics.median(abs(v - median) for v in observed) if observed else None
            reason = ("sensitivity_omission" if name in omitted_features else
                      "all_missing" if not observed else
                      "constant" if min(observed) == max(observed) else None)
            self.reference_stats.append(dict(name=name, median=median,
                                            minimum=min(observed) if observed else None,
                                            maximum=max(observed) if observed else None,
                                            mad=mad, observed_session_count=len(observed),
                                            omitted_reason=reason))
            if reason is None:
                self.active.append(i)
                self.fill.append(median)
        if not self.active:
            raise UnusableCohort("No varying observed features in reference cohort")
        if any(np.all(np.isnan(row[self.active])) for row in raw):
            raise UnusableCohort("Reference session has no observed active features")
        payload = dict(feature_schema_version=FEATURE_VERSION, feature_names=FEATURE_NAMES,
                       rows=[dict(session_id=sid, values=reference[sid].values) for sid in ids])
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                           allow_nan=False).encode()).hexdigest()
        self.metadata = dict(
            model_type="IsolationForest", config_version=CONFIG_VERSION,
            feature_schema_version=FEATURE_VERSION, feature_names=list(FEATURE_NAMES),
            config=dict(CONFIG), random_seed=CONFIG["random_state"],
            reference_size=len(ids), reference_session_ids=ids, reference_digest=digest,
            dependency_versions={"scikit-learn": sklearn.__version__, "numpy": np.__version__,
                                 "scipy": scipy.__version__},
            preprocessing="reference-median imputation; omit all-missing/constant columns; no scaling or transforms",
            active_features=[FEATURE_NAMES[i] for i in self.active],
            sensitivity_omissions=[name for name in FEATURE_NAMES if name in omitted_features],
            reference_statistics=self.reference_stats,
            reference_imputations={sid: [FEATURE_NAMES[i] for i in self.active if np.isnan(raw[r, i])]
                                   for r, sid in enumerate(ids)},
            score_definition="negative IsolationForest.score_samples; higher = more unusual relative to this reference",
        )
        self.estimator = IsolationForest(**CONFIG).fit(self._transform(raw))

    def _transform(self, raw):
        active = raw[:, self.active].copy()
        return np.where(np.isnan(active), np.asarray(self.fill), active)

    def score(self, rows: Mapping[str, SessionFeatures]) -> list[dict]:
        ids, raw = _matrix(rows)
        if not ids:
            return []
        if any(np.all(np.isnan(row[self.active])) for row in raw):
            raise ValueError("Cannot score a session with no observed active features")
        # An ID already in the reference cannot silently denote a different row.
        if any(sid in self.reference and rows[sid] != self.reference[sid] for sid in ids):
            raise ValueError("Reference identity reused with different features/provenance")
        scores = -self.estimator.score_samples(self._transform(raw))
        result = []
        for r, sid in enumerate(ids):
            measurements = []
            for i, feature in enumerate(rows[sid].features):
                stats = self.reference_stats[i]
                value, median, mad = feature.value, stats["median"], stats["mad"]
                deviation = ((value - median) / (1.4826 * mad)
                             if value is not None and median is not None and mad is not None and mad > 0 else None)
                measurements.append(dict(
                    feature=feature.name, unit=feature.unit, value=value,
                    reference_median=median, reference_minimum=stats["minimum"],
                    reference_maximum=stats["maximum"], robust_deviation=deviation,
                    deviation_note="(value - reference median) / (1.4826 * MAD); undefined when missing or MAD=0",
                    valid_sample_count=feature.valid_count, eligible_sample_count=feature.eligible_count,
                    invalid_sample_count=len(feature.issues),
                    contributing_turn_ids=list(feature.contributing_turn_ids),
                    used_by_model=i in self.active,
                    imputed_for_model=i in self.active and value is None,
                    model_input=(self.fill[self.active.index(i)] if value is None else value)
                    if i in self.active else None,
                ))
            descriptive = sorted([m for m in measurements if m["robust_deviation"] is not None],
                                 key=lambda m: (-abs(m["robust_deviation"]), FEATURE_NAMES.index(m["feature"])))[:3]
            result.append(dict(session_id=sid, unusualness_score=float(scores[r]),
                               scoring_context="reference_cohort" if sid in self.reference else "unseen_session",
                               measurements=measurements, unusual_measurements=descriptive))
        return sorted(result, key=lambda row: (-row["unusualness_score"], row["session_id"]))
