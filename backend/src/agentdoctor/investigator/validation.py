"""Reject whole invalid drafts. Reference validity is not semantic entailment."""

import json
import math

from .models import InvestigatorContext
from .output_models import InvestigatorDraft


class InvalidInvestigation(ValueError):
    pass


def strict_json(raw: str):
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Nonfinite JSON")
        return number
    return json.loads(raw, object_pairs_hook=unique_object, parse_float=finite_float,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))


def validate_output(raw: str, context: InvestigatorContext) -> InvestigatorDraft:
    return validate_draft(raw, context, InvestigatorDraft)


def validate_draft(raw: str, context: InvestigatorContext, model):
    try:
        if not isinstance(raw, str) or len(raw.encode()) > 16000:
            raise ValueError("Output bounds")
        draft = model.model_validate(strict_json(raw))
        evidence = {r.ref for r in context.records if r.kind not in ("finding", "annotation")}
        supplied = evidence | {g.ref for g in context.known_gaps}
        def refs(values, allowed):
            if len(set(values)) != len(values) or not set(values) <= allowed:
                raise ValueError("Invalid reference")
        def ids(values):
            keys = [v.id for v in values]
            if len(keys) != len(set(keys)):
                raise ValueError("Duplicate ID")
            return set(keys)
        hs, ms = ids(draft.hypotheses), ids(draft.missing_evidence)
        ids(draft.experiments)
        refs(draft.observed_evidence_refs, evidence)
        for h in draft.hypotheses:
            refs(h.supporting_refs, evidence)
            refs(h.weakening_refs, evidence)
            refs(h.missing_evidence_ids, ms)
            if any(h.id not in next(m for m in draft.missing_evidence if m.id == mid).hypothesis_ids
                   for mid in h.missing_evidence_ids):
                raise ValueError("Inconsistent missing-evidence relationship")
        for m in draft.missing_evidence:
            refs(m.hypothesis_ids, hs)
            refs(m.motivating_refs, supplied)
        for x in draft.experiments:
            refs(x.hypothesis_ids, hs)
            refs(x.motivating_refs, supplied)
        if draft.outcome == "abstained":
            if hs or ms or draft.experiments or draft.abstention_reason is None:
                raise ValueError("Invalid abstention")
        elif not hs or not ms or not draft.experiments or draft.abstention_reason is not None:
            raise ValueError("Incomplete investigation")
        elif not hs <= {hid for x in draft.experiments for hid in x.hypothesis_ids}:
            raise ValueError("Hypothesis has no experiment")
        return draft
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise InvalidInvestigation("Investigator output rejected") from None
