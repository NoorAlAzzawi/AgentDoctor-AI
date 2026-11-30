"""Read-only coverage/provenance report of the application store, not fixtures.

Run from backend: uv run python scripts/report_session_features.py [--json]
JSON includes provenance; session IDs are row metadata, never numeric inputs.
No output files, model artifacts or scores are created.
"""

import argparse
import json

from agentdoctor.anomalies.features import FEATURE_NAMES, extract_features
from agentdoctor.models import Session
from agentdoctor.store import DEFAULT_DATA_DIR


def recorded_report() -> list[dict]:
    sessions = [Session.model_validate_json(path.read_text())
                for path in sorted(DEFAULT_DATA_DIR.glob("*.json"))]
    seen_ids, seen_sources = set(), set()
    rows = []
    for session in sessions:
        if session.synthetic or session.source.synthetic:
            raise ValueError("Application reference report cannot include synthetic sessions")
        if session.id in seen_ids or session.source.original_name in seen_sources:
            raise ValueError("Application reference report cannot include duplicate recordings")
        seen_ids.add(session.id)
        seen_sources.add(session.source.original_name)
        rows.append({"session_id": session.id, "extraction": extract_features(session).to_dict()})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Include all provenance and quality flags")
    args = parser.parse_args()
    rows = recorded_report()
    if args.json:
        print(json.dumps(rows, indent=2, allow_nan=False))
        return
    print("Feature schema v1; measurements only. Coverage = valid/eligible turns.")
    print("session | " + " | ".join(FEATURE_NAMES))
    for row in rows:
        cells = []
        for feature in row["extraction"]["features"]:
            value = feature["value"]
            text = "missing" if value is None else f"{value:.6g}"
            cells.append(f"{text} [{feature['valid_count']}/{feature['eligible_count']}; "
                         f"missing={feature['missing_count']}; invalid={len(feature['issues'])}]")
        print(row["session_id"] + " | " + " | ".join(cells))


if __name__ == "__main__":
    main()
