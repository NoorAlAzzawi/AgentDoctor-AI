import { useEffect, useState } from "react";
import { api } from "./data";
import type { MLAnalysis, MLFeatureName, MLMeasurement } from "./types";

const labels: Record<MLFeatureName, string> = {
  response_latency_median_s: "Response latency",
  llm_ttft_median_s: "LLM time to first token",
  tts_ttfb_median_s: "TTS time to first audio",
  playback_latency_median_s: "Playback latency",
  transcription_delay_median_s: "Transcription delay",
  interrupted_agent_turn_share: "Interrupted agent turn share",
};
function value(n: number | null, unit: MLMeasurement["unit"]) {
  return n === null
    ? "n/a"
    : `${n.toFixed(unit === "s" ? 2 : 3)}${unit === "s" ? " s" : " (fraction)"}`;
}
function Measurement({ m }: { m: MLMeasurement }) {
  return (
    <article className="ml-measurement">
      <h3>{labels[m.feature]}</h3>
      <dl>
        <div>
          <dt>Session</dt>
          <dd>{value(m.value, m.unit)}</dd>
        </div>
        <div>
          <dt>Reference median</dt>
          <dd>{value(m.reference_median, m.unit)}</dd>
        </div>
        <div>
          <dt>Reference range</dt>
          <dd>
            {value(m.reference_minimum, m.unit)} –{" "}
            {value(m.reference_maximum, m.unit)}
          </dd>
        </div>
      </dl>
      <p className="note">
        Samples: {m.valid_sample_count}/{m.eligible_sample_count} valid /
        eligible
      </p>
      {m.valid_sample_count < 3 && (
        <p className="ml-support">
          Limited measurement support: {m.valid_sample_count} valid turn
          {m.valid_sample_count === 1 ? "" : "s"}; interpret cautiously.
        </p>
      )}
      {m.valid_sample_count < m.eligible_sample_count && (
        <p className="note">
          Some eligible measurements are missing or invalid.
        </p>
      )}
      {m.invalid_sample_count > 0 && (
        <p className="note">
          Excluded invalid samples: {m.invalid_sample_count}
        </p>
      )}
      {m.imputed_for_model && (
        <p className="note">
          No session value available; the model used the reference median.
        </p>
      )}
      {!m.used_by_model && (
        <p className="note">
          Not used by the model: no varying observed reference values.
        </p>
      )}
      <p className="note">
        Robust deviation:{" "}
        {m.robust_deviation === null ? "n/a" : m.robust_deviation.toFixed(2)}
      </p>
    </article>
  );
}

export function MLAnalysisPanel({ analysis }: { analysis: MLAnalysis }) {
  if (analysis.status === "unavailable")
    return (
      <>
        <p>{analysis.message}</p>
        <p className="note">No score or rank is available.</p>
        <details>
          <summary>Interpretation limits</summary>
          {analysis.caveats.map((c) => (
            <p className="note" key={c}>
              {c}
            </p>
          ))}
        </details>
      </>
    );
  const shown = analysis.unusual_measurements.length
    ? analysis.unusual_measurements
    : analysis.measurements.slice(0, 3);
  const other = analysis.measurements.filter(
    (m) => !shown.some((s) => s.feature === m.feature),
  );
  return (
    <>
      <div className="ml-scores">
        <p>
          Unusualness score{" "}
          <strong>{analysis.unusualness_score.toFixed(3)}</strong>
        </p>
        <p>
          Reference-cohort rank{" "}
          <strong>
            {analysis.reference_rank} of {analysis.reference_size}
          </strong>
        </p>
      </div>
      <div className="ml-measurements">
        {shown.map((m) => (
          <Measurement key={m.feature} m={m} />
        ))}
      </div>
      <p className="note">
        Descriptive unusual measurements are not causal explanations or exact
        model attribution.
      </p>
      <details>
        <summary>Additional measurements & reference details</summary>
        <div className="ml-measurements">
          {other.map((m) => (
            <Measurement key={m.feature} m={m} />
          ))}
        </div>
        <p className="note">
          {analysis.model_type} · feature schema{" "}
          {analysis.feature_schema_version} · {analysis.config_version} · scored
          within the reference cohort
        </p>
        <p className="note ml-digest">
          Reference identifier: {analysis.reference_digest}
        </p>
        {analysis.caveats.slice(2).map((c) => (
          <p className="note" key={c}>
            {c}
          </p>
        ))}
      </details>
    </>
  );
}

export function MLBehavioralAnalysis({ sessionId }: { sessionId: string }) {
  const [state, setState] = useState<{
    id: string;
    data?: MLAnalysis;
    error?: boolean;
  }>({ id: sessionId });
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setState({ id: sessionId });
    api
      .mlAnalysis(sessionId)
      .then((data) => {
        if (active) setState({ id: sessionId, data });
      })
      .catch(() => {
        if (active) setState({ id: sessionId, error: true });
      });
    return () => {
      active = false;
    };
  }, [sessionId, retry]);
  const current = state.id === sessionId ? state : { id: sessionId };
  return (
    <section
      className="panel ml-analysis"
      aria-labelledby="ml-analysis-heading"
    >
      <div className="section-head">
        <h2 id="ml-analysis-heading">ML Behavioral Analysis</h2>
        <span className="ml-experimental">Experimental</span>
      </div>
      <p className="note">
        Behavioral deviation relative to the current recorded reference cohort;
        not a probability of failure. A high unusualness score does not
        establish that a failure occurred.
      </p>
      <p className="note">
        Deterministic findings remain the source of truth for observed failures.
        Rankings may change as the reference cohort changes.
      </p>
      {current.data ? (
        <MLAnalysisPanel analysis={current.data} />
      ) : current.error ? (
        <>
          <p role="status">
            ML behavioral analysis could not be loaded. Conversation and
            deterministic findings remain available.
          </p>
          <button onClick={() => setRetry((n) => n + 1)}>
            Retry ML analysis
          </button>
        </>
      ) : (
        <p role="status">Loading experimental measurements…</p>
      )}
    </section>
  );
}
