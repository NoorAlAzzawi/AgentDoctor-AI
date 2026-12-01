"""Ephemeral citation registry. Never serialized into the outbound context."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CanonicalSource:
    session_id: str
    finding_id: str
    kind: str
    source_id: str


class CitationRegistry:
    def __init__(self):
        self._sources: dict[str, CanonicalSource] = {}

    def add(self, source: CanonicalSource) -> str:
        if len(self._sources) >= 100:
            raise ValueError("Context limit exceeded")
        ref = f"R{len(self._sources)+1:03d}"
        self._sources[ref] = source
        return ref

    def resolve(self, ref: str) -> CanonicalSource:
        return self._sources[ref]

    def bindings(self) -> list[dict]:
        return [dict(ref=ref, session_id=s.session_id, finding_id=s.finding_id,
                     kind=s.kind, source_id=s.source_id) for ref, s in self._sources.items()]
