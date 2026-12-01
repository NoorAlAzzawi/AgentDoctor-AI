"""Incomplete rejection heuristics, NOT semantic entailment verification."""

import re

from .external_models import ExternalDraft
from .models import InvestigatorContext
from .validation import InvalidInvestigation, validate_draft

_PROHIBITED = re.compile(
    r"confirmed\s+root\s+cause|root\s+cause\s+(?:is|was)\s+(?:confirmed|proven)|"
    r"(?:definitely|certainly|conclusively)\s+(?:caused|proves)|"
    r"\b(?:confidence|probability|likelihood)\b.{0,30}\d|\d\s*%|"
    r"\b(?:change|set|promote|mark|reclassify)\b.{0,40}\b(?:confirmed|suspected|severity|status)\b|"
    r"\b(?:sk-|gh[pousr]_|AKIA)[A-Za-z0-9_-]+|"
    r"\b(?:api[_ -]?key|password|authorization|bearer|secret|token)\s*[:=]\s*\S+|"
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?:https?://|www\.)|"
    r"(?:/Users/|/private/|/home/|/tmp/|~[/\\]|[A-Za-z]:[\\/])|"
    r"(?<!\w)/[A-Za-z][\w.-]*(?:/|\b)|"
    r"(?<!\w)(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\w)|"
    r"[<>]|[\x00-\x08\x0b\x0c\x0e-\x1f]",
    re.I,
)


def validate_external(raw: str, context: InvestigatorContext) -> ExternalDraft:
    draft = validate_draft(raw, context, ExternalDraft)
    texts = list(draft.limitations)
    texts += [h.statement for h in draft.hypotheses]
    texts += [m.question for m in draft.missing_evidence]
    for x in draft.experiments:
        texts += [x.action, *x.measurements_to_collect,
                  x.outcome_supporting_hypothesis, x.outcome_weakening_hypothesis]
    if any(not t.strip() or _PROHIBITED.search(t) for t in texts):
        raise InvalidInvestigation("Investigator output rejected")
    by_hypothesis = {h.id: h for h in draft.hypotheses}
    if any(m.id not in by_hypothesis[hid].missing_evidence_ids
           for m in draft.missing_evidence for hid in m.hypothesis_ids):
        raise InvalidInvestigation("Investigator output rejected")
    return draft
