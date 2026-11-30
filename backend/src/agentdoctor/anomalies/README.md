# Session feature preparation (experimental)

Phase 1 only: no training, model, anomaly score, prediction or classification.
Existing deterministic findings and Failure Fingerprints are unchanged.

`extract_features(Session)` returns immutable schema-version `1` data. Its
`values` property is the numeric-input boundary, in this fixed order:

1. Median agent response latency (`e2e_latency_s`), seconds
2. Median agent LLM TTFT (`llm_ttft_s`), seconds
3. Median agent TTS TTFB (`tts_ttfb_s`), seconds
4. Median agent playback latency (`playback_latency_s`), seconds
5. Median user transcription delay (`transcription_delay_s`), seconds
6. Interrupted agent turns / all agent turns, fraction

Medians are calculated from turns, not cached summaries, without rounding.
Zero is valid. Missing measurements remain missing. Negative/nonfinite samples
are excluded with explicit per-turn issues; a value based on remaining samples
must be interpreted alongside its coverage. No valid samples means `None`.
No agent turns means a missing interruption share, not zero. An absent interruption
flag follows the normalized schema's existing `False` default; this layer cannot
recover whether the raw report originally omitted it.

Each feature includes its unit, source field, eligible/valid/missing sample counts,
contributing normalized turn IDs and invalid-sample issues. The share also includes
its numerator count/turn IDs. IDs are sorted deterministically; duplicate or
non-normalized turn IDs are rejected. No feature uses timeline events, so event
provenance does not apply. Changing feature definitions/order requires a version bump.

From `backend/`, inspect the application store without writing any files:

```bash
uv run python scripts/report_session_features.py
uv run python scripts/report_session_features.py --json
```

The JSON report includes full provenance; session IDs are row metadata, never
model inputs. Only `data/sessions/*.json` is read, not test fixtures. Either
synthetic flag or duplicate session/source identities cause rejection. Duplicate
source detection relies on the store's provenance identities, not transcript matching.

Do not pass provenance, IDs or quality metadata as model inputs. No transcript,
instructions, notes, model identities, findings or fingerprint data are exported.
The current 11 recordings share scripts, have unequal lengths and are not independent
trials. Some timings reflect recording/commitment artifacts; coverage and contributing
sample counts must accompany interpretation. These features establish no accuracy,
causation or failure probability.
