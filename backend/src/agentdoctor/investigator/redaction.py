"""Conservative outbound excerpts, separate from public-session sanitization.

Unknown vocabulary is masked, never learned from session text. Scheduling spans
and identity equality tokens are the only selectively retained textual numbers.
This is deliberately lossy, not a general-purpose PII recognizer or a guarantee
against semantic/covert disclosure. It authorizes no external transmission.
"""

import re
from datetime import date


class PrivacyBoundaryError(ValueError):
    """Safe generic failure; never interpolate the rejected payload."""


_MONTHS = "january february march april may june july august september october november december".split()
_DATE = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{1,2})/(\d{1,2})/(\d{4})\b", re.I)
_PHONE = re.compile(r"(?<!\w)(?:\+\d{1,3}[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?!\w)")
_SCHEDULE = re.compile(r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\b(?:\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)(?=\W|$)", re.I)
# A fixed task vocabulary, not a dictionary assembled from the dataset. Unknown
# words (including names, organizations, profile/symptom terms) become masks.
_WORDS = set("""
a about actual after again agent agent's agents all already also am an and another any anything are around as ask asked asking at audio available awaiting away back be because before behavior both but by bye call called caller calling calls can can't cannot catch check closing committed commitment complete completed condition configuration confirm confirmation confirmed contains context conversation corrected correction could couldn't created day delay delivery detector different did didn't direction directions disconnection dispatched dispatch do does doesn't done don't during each early else end end_call ended ending endpointing enough entrance error event evidence exact execution explaining farewell farewells feel final finished first for forward fragment from full gave generation get give given go good goodbye got great had hang has have haven't hear heard hello help here hi hold hour how i i'd i'll i'm i've id if in incorrect inferred information instruction instructions interruption interrupted is isn't it it's its just know last later latest like limit listening llm longer lost main make maximum may mean measured measurement microphone mid might missing model more my need never next no not nothing now number observed occurred of office oh okay on once one only or other our out output over own pause paused pauses possible possibly prepared previous probabilities produced produces profile question reached reach read readback recorded recording reference relative repeat repeated replied reply reported request requested resumed right said same say scenario script selection session set should side sides silence so some something sorry speaking speech started state still stop stopped stricter substantive sure take tell test than thank thanks that that's the their them then there these they thing think thinking this those three through time timed timing timeout to together too tool trace transcript transcription trigger true try turn turns two uncertain under unfinished unresolved until up use used user user's using value voice wait waited waiting want was wasn't way we well were what when where whether which who why will with without work works would yes yet you you'd you'll you're you've your
""".split())
_NUMBER_WORDS = set("zero one two three four five six seven eight nine ten eleven twelve".split())
_SENTENCE_WORDS = set("i hi hello yes no okay sure thanks thank what how can could would do did is are have good goodbye sorry please it that there this the my your we you at for but and oh after when if only use all".split())


class OutboundRedactor:
    def __init__(self, instructions: str | None):
        # Only identity fields are read to remove matching text elsewhere. The
        # prompt itself is never exported or used as instructions by this layer.
        if len(instructions or "") > 16000:
            raise PrivacyBoundaryError("Privacy projection unavailable")
        self.identities = []
        for line in (instructions or "").splitlines():
            match = re.match(r"\s*[-*]?\s*(?:full name|name|practice|clinician|doctor)\s*:\s*(.+)$", line, re.I)
            if match and len(match[1].strip()) >= 2:
                self.identities.append(match[1].strip())
        self.tokens: dict[tuple[str, str], str] = {}

    def _identity_token(self, kind: str, key: str) -> str:
        pair = (kind, key)
        if pair not in self.tokens:
            n = sum(k[0] == kind for k in self.tokens)
            if n >= 26:
                raise PrivacyBoundaryError("Privacy projection unavailable")
            self.tokens[pair] = f"[{kind}_{chr(65 + n)}]"
        return self.tokens[pair]

    def text(self, text: str, *, identity_semantics=False, preserve_schedule=False) -> tuple[str, bool]:
        if len(text) > 8000 or any(ord(c) < 32 and c not in "\n\r\t" for c in text):
            raise PrivacyBoundaryError("Privacy projection unavailable")
        # Avoid Unicode obfuscation and placeholder forgery. Common punctuation
        # has an explicit normalization; other non-ASCII text abstains for v1.
        normalized = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-", "…": "...", "→": "->"}))
        if not normalized.isascii():
            raise PrivacyBoundaryError("Privacy projection unavailable")
        spans = []
        def protect(value):
            spans.append(value)
            return f"\x01{len(spans)-1}\x02"
        mask = lambda _: protect("[REDACTED]")
        value = re.sub(r"\[[^\]]*\]", mask, normalized)
        # Credentials, contact and path patterns are removed BEFORE date/time
        # preservation, so a secret containing '8 AM' cannot be preserved whole.
        for pattern in (
            r"-----BEGIN[\s\S]*?PRIVATE KEY-----[\s\S]*?-----END[\s\S]*?PRIVATE KEY-----",
            r"\b(?:password|passphrase|secret|api[_ -]?key|token|authorization|bearer)\b[^\n.!?]*",
            r"\b(?:sk-|gh[pousr]_|AKIA)[A-Za-z0-9_\-]+",
            r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
            r"(?:https?://|wss?://|www\.)[^\s<>]+",
            r"(?:[A-Za-z]:[\\/]|~[/\\]|(?<!\w)/)[^\s,;\"<>]+",
            r"\b[A-Za-z_.~-][A-Za-z0-9_.~-]*[/\\][A-Za-z0-9_/\\.~-]+",
            r"\b(?:call|room|job|request|deployment)[_-](?:id[_:= -]*)?[A-Za-z0-9_-]+",
        ):
            value = re.sub(pattern, mask, value, flags=re.I)
        for identity in sorted(self.identities, key=lambda x: (-len(x), x.casefold())):
            value = re.sub(re.escape(identity), mask, value, flags=re.I)
        # Explicit identity introductions, even if a name happens to be a normal
        # vocabulary word. Non-identity conversation following punctuation stays.
        value = re.sub(r"\b(?:my name is|name\s*:|dr\.?|doctor)\s+[A-Za-z]+(?:\s+[A-Z][a-z]+)*", mask, value, flags=re.I)
        def replace_date(match):
            if not identity_semantics:
                return protect("[DATE_REDACTED]")
            try:
                if match[1]:
                    key = date(int(match[3]), _MONTHS.index(match[1].lower())+1, int(match[2])).isoformat()
                elif match[4]:
                    key = date(int(match[4]), int(match[5]), int(match[6])).isoformat()
                else:
                    if int(match[7]) <= 12 and int(match[8]) <= 12 and match[7] != match[8]:
                        raise PrivacyBoundaryError("Ambiguous identity date")
                    key = date(int(match[9]), int(match[7]), int(match[8])).isoformat()
            except ValueError:
                raise PrivacyBoundaryError("Ambiguous identity date") from None
            return protect(self._identity_token("DOB", key))
        value = _DATE.sub(replace_date, value)
        def replace_phone(match):
            digits = re.sub(r"\D", "", match[0])
            # Local ten-digit numbers follow this dataset's US convention;
            # explicit other country prefixes must never collapse together.
            key = "1" + digits if len(digits) == 10 else digits
            return protect(self._identity_token("PHONE", key) if identity_semantics else "[CONTACT_REDACTED]")
        value = _PHONE.sub(replace_phone, value)
        if preserve_schedule:
            value = _SCHEDULE.sub(lambda m: protect(m[0]), value)
            # Keep missing-hour markers for the STT omission finding.
            value = re.sub(r"\b[ap]\.?m\.?(?=\W|$)", lambda m: protect(m[0]), value, flags=re.I)
        def word(match):
            w = match[0]
            if w.lower() in _NUMBER_WORDS or (w[0].isupper() and w.lower() not in _SENTENCE_WORDS):
                return "[REDACTED]"
            return w if w.lower() in _WORDS else "[REDACTED]"
        # Scan only outside protected spans; the markers cannot be supplied by
        # input because control characters were rejected above.
        parts = re.split(r"(\x01[0-9]+\x02)", value)
        for i, part in enumerate(parts):
            if not re.fullmatch(r"\x01[0-9]+\x02", part):
                part = re.sub(r"[A-Za-z_]+(?:'[A-Za-z]+)?|[0-9]+(?:\.[0-9]+)?", word, part)
                parts[i] = part
        value = "".join(parts)
        value = re.sub(r"\x01([0-9]+)\x02", lambda m: spans[int(m[1])], value)
        value = re.sub(r"(?:\[REDACTED\][ \t]*){2,}", "[REDACTED] ", value).strip()
        if len(value) > 1600:
            raise PrivacyBoundaryError("Privacy projection unavailable")
        if re.search(r"https?://|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|/Users/|/private/|[A-Za-z]:\\", value, re.I):
            raise PrivacyBoundaryError("Privacy projection unavailable")
        return value, value != text
