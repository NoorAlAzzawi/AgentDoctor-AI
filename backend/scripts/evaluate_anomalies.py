"""Offline exploratory reference-cohort ranking; stdout only, no saved model.

From backend: uv run python scripts/evaluate_anomalies.py [--json] [--sensitivity]
No diagnostic labels are read or produced. No evaluation against failure labels.
"""

import argparse
import json

from agentdoctor.anomalies.baseline import OfflineBaseline
from agentdoctor.anomalies.features import FEATURE_NAMES, extract_features
from agentdoctor.models import Session
from agentdoctor.store import DEFAULT_DATA_DIR
from report_session_features import recorded_report

LIMITATIONS = [
    "Exploratory reference-cohort scoring, not held-out evaluation; only 11 recorded sessions.",
    "Unusual telemetry does not establish a failure or its cause. No diagnostic labels are produced.",
    "Repeated/shared scripts are not independent trials; pipeline and role confounds remain.",
    "Short sessions have weak measurement support. Recording/commitment timing can be unusual.",
    "Ranking can change as the reference cohort changes; scores across baselines are not comparable.",
    "Unusual measurements describe marginal deviations, not causal explanations or exact model attribution.",
]


def evaluate(*, sensitivity=False):
    # Reuse Phase 1's strict store boundary and synthetic/duplicate checks.
    report = recorded_report()
    rows = {r["session_id"]: extract_features(Session.model_validate_json(
        (DEFAULT_DATA_DIR / f"{r['session_id']}.json").read_text())) for r in report}
    baseline = OfflineBaseline(rows)
    result = dict(limitations=LIMITATIONS, metadata=baseline.metadata, ranking=baseline.score(rows))
    if sensitivity:
        # Predeclared checks, never used to select/tune the published baseline.
        experiments = {}
        def summarize(model):
            return dict(metadata=model.metadata, ranking=[
                {key: row[key] for key in ("session_id", "unusualness_score", "scoring_context")}
                for row in model.score(rows)])
        for feature in FEATURE_NAMES:
            model = OfflineBaseline(rows, omitted_features=(feature,))
            experiments[f"omit:{feature}"] = summarize(model)
        # Influence of each reference member, not just a selected interesting session.
        for sid in sorted(rows):
            model = OfflineBaseline({k: v for k, v in rows.items() if k != sid})
            experiments[f"leave_reference_out:{sid}"] = summarize(model)
        result["sensitivity_rankings"] = experiments
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--sensitivity", action="store_true")
    args = parser.parse_args()
    report = evaluate(sensitivity=args.sensitivity)
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    print("\n".join(report["limitations"]))
    print(json.dumps(report["metadata"], indent=2, allow_nan=False))
    print("rank | session | unusualness | " + " | ".join(FEATURE_NAMES))
    for rank, row in enumerate(report["ranking"], 1):
        print(f"{rank} | {row['session_id']} | {row['unusualness_score']:.6f} | " +
              " | ".join("missing" if m["value"] is None else f"{m['value']:.6g}"
                         for m in row["measurements"]))
        print("  Descriptive measurements: " + "; ".join(
            f"{m['feature']}={m['value']:.6g}, reference median={m['reference_median']:.6g}, "
            f"range=[{m['reference_minimum']:.6g}, {m['reference_maximum']:.6g}], "
            f"n={m['valid_sample_count']}/{m['eligible_sample_count']}, "
            f"robust deviation={m['robust_deviation']:.3f}" for m in row["unusual_measurements"]))
    if args.sensitivity:
        print(json.dumps(report["sensitivity_rankings"], indent=2))


if __name__ == "__main__":
    main()
