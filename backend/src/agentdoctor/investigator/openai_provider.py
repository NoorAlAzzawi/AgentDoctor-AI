"""One fixed, bounded Responses request. No probes, retries, logs or persistence."""

import asyncio
from collections import deque
import hashlib
import math
import time

import httpx

from .external_models import ExternalDraft
from .models import InvestigatorContext
from .prompts import INSTRUCTIONS
from .providers import ProviderUnavailable
from .validation import InvalidInvestigation, strict_json

ENDPOINT = "https://api.openai.com/v1/responses"
MODEL = "gpt-5.4-2026-03-05"
EXTERNAL_TIMEOUT_S = 60.0
MAX_ENVELOPE_BYTES = 128 * 1024


class ExternalFailure(Exception):
    pass


class ExternalRateLimit(Exception):
    pass


class ProviderRefused(Exception):
    pass


class OpenAIProvider:
    mode = "openai"

    def __init__(self, key: str | None, *, transport: httpx.AsyncBaseTransport | None = None):
        self.available = bool(key and key.strip())
        # Constructed only in explicit openai mode. Ignore proxy/SSL environment
        # routing; endpoint, headers, model and TLS verification are server-owned.
        self._client = httpx.AsyncClient(
            headers={"Authorization": "Bearer " + (key or ""), "Content-Type": "application/json",
                     "Accept-Encoding": "identity"},
            transport=transport, trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(60.0, connect=5.0), limits=httpx.Limits(max_connections=1),
        ) if self.available else None
        self._active: set[str] = set()
        self._dispatches: deque[float] = deque()
        self._total = 0
        self._cooldown_until = 0.0

    async def aclose(self):
        if self._client is not None:
            await self._client.aclose()

    async def generate(self, context: InvestigatorContext) -> str:
        if not self.available or self._client is None:
            raise ProviderUnavailable()
        # No await between checking and acquiring: one event-loop-local slot,
        # shared by all requests/tabs for this process. No waiting queue.
        payload_text = context.model_dump_json(by_alias=True)
        if len(payload_text.encode()) > 24000:
            raise InvalidInvestigation("Investigator output rejected")
        identity = hashlib.sha256(payload_text.encode()).hexdigest()
        now = time.monotonic()
        while self._dispatches and self._dispatches[0] <= now - 60:
            self._dispatches.popleft()
        if (self._active or identity in self._active or len(self._dispatches) >= 5
                or self._total >= 20 or now < self._cooldown_until):
            raise ExternalRateLimit()
        self._active.add(identity)
        try:
            self._dispatches.append(now)
            self._total += 1
            async with asyncio.timeout(EXTERNAL_TIMEOUT_S):
                return await self._request(payload_text)
        except httpx.TimeoutException:
            raise TimeoutError() from None
        except httpx.HTTPError:
            raise ExternalFailure() from None
        finally:
            self._active.discard(identity)

    async def _request(self, context_json: str) -> str:
        payload = {
            "model": MODEL, "reasoning": {"effort": "medium"},
            "instructions": INSTRUCTIONS,
            "input": [{"role": "user", "content": [{"type": "input_text", "text": context_json}]}],
            "text": {"format": {"type": "json_schema", "name": "investigator_external_v2",
                                  "strict": True, "schema": ExternalDraft.model_json_schema()}},
            "max_output_tokens": 4096, "store": False, "background": False, "stream": False,
        }
        async with self._client.stream("POST", ENDPOINT, json=payload) as response:
            if response.status_code in (401, 403, 404):
                raise ProviderUnavailable()
            if response.status_code == 429:
                try:
                    delay = float(response.headers.get("retry-after", "60"))
                    if not math.isfinite(delay):
                        delay = 60
                except ValueError:
                    delay = 60
                self._cooldown_until = time.monotonic() + max(1, min(delay, 60))
                raise ExternalRateLimit()
            if response.status_code != 200:
                raise ExternalFailure()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                # Do not let automatic decompression defeat envelope bounds.
                raise InvalidInvestigation("Investigator output rejected")
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                if len(raw) + len(chunk) > MAX_ENVELOPE_BYTES:
                    raise InvalidInvestigation("Investigator output rejected")
                raw.extend(chunk)
        try:
            envelope = strict_json(raw.decode())
            if (not isinstance(envelope, dict) or envelope.get("status") != "completed"
                    or envelope.get("error") is not None or envelope.get("incomplete_details") is not None):
                raise ValueError()
            output = envelope["output"]
            if not isinstance(output, list) or len(output) > 8:
                raise ValueError()
            texts, refused = [], False
            for item in output:
                if not isinstance(item, dict):
                    raise ValueError()
                if item.get("type") == "reasoning":
                    continue  # Not requested, displayed, logged or persisted.
                if item.get("type") != "message" or item.get("role") != "assistant" or item.get("status") != "completed":
                    raise ValueError()
                if not isinstance(item.get("content"), list):
                    raise ValueError()
                for part in item["content"]:
                    if part.get("type") == "refusal" and isinstance(part.get("refusal"), str):
                        refused = True
                    elif part.get("type") == "output_text" and isinstance(part.get("text"), str):
                        texts.append(part["text"])
                    else:
                        raise ValueError()
            if refused:
                if texts:
                    raise ValueError()
                raise ProviderRefused()
            if len(texts) != 1 or len(texts[0].encode()) > 16000:
                raise ValueError()
            return texts[0]
        except (ValueError, KeyError, TypeError, RecursionError, UnicodeError, AttributeError):
            raise InvalidInvestigation("Investigator output rejected") from None
