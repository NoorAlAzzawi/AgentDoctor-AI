import { useEffect, useId, useRef, useState } from "react";
import { api, human, InvestigatorRequestError, mockMode } from "./data";
import type {
  InvestigatorCapabilities,
  InvestigatorContextPreview,
  InvestigatorResult,
  InvestigatorSourceRecord,
  InvestigatorContext,
} from "./types";

function Source({
  record,
}: {
  record: InvestigatorSourceRecord | InvestigatorContext["known_gaps"][number];
}) {
  if ("description" in record) return <p>{record.description}</p>;
  if (record.kind === "transcript")
    return (
      <p>
        {record.role}: {record.text}
      </p>
    );
  if (record.kind === "evidence") return <p>{record.excerpt}</p>;
  if (record.kind === "metric")
    return (
      <p>
        {human(record.name)}: {record.value} {record.unit}
      </p>
    );
  if (record.kind === "config")
    return (
      <p>
        {human(record.key)}: {String(record.value ?? "n/a")}
      </p>
    );
  if ("data" in record)
    return (
      <p>
        {human(record.kind)} at {record.t_s.toFixed(3)} s ·{" "}
        {JSON.stringify(record.data)}
      </p>
    );
  return <p>{human(record.kind)}</p>;
}

export function InvestigatorOutput({
  result,
  onNavigate,
}: {
  result: InvestigatorResult;
  onNavigate: (id: string) => void;
}) {
  const draft = result.investigation;
  const external = result.mode === "openai";
  function citations(refs: string[]) {
    return refs.map((ref) => {
      const citation = result.citations.find((c) => c.ref === ref);
      if (!citation) return <p key={ref}>Reference unavailable.</p>;
      const target =
        citation.navigation?.turn_id ?? citation.navigation?.event_id;
      return (
        <div className="investigator-citation" key={ref}>
          {target ? (
            <button
              type="button"
              onClick={() => onNavigate(target)}
              aria-label={`Open source ${ref}`}
            >
              {ref} ↗
            </button>
          ) : (
            <strong>{ref} · reference only</strong>
          )}
          <Source record={citation.record} />
        </div>
      );
    });
  }
  return (
    <div className="investigator-output">
      <p>
        <strong>AI-generated · Requires review</strong>
      </p>
      <p>
        {result.provider_label}. {external
          ? "Hypotheses are unverified. Citation validity does not establish entailment or causation."
          : "This is integration-test output, not real AI reasoning."}
      </p>
      {result.status === "provider_refused" && <p role="status">OpenAI declined this request. No investigation was generated.</p>}
      {!draft && <><h5>Limitations</h5>{result.limitations.map(l => <p className="note" key={l}>{l}</p>)}</>}
      {draft && <>
      {draft.outcome === "abstained" && (
        <p role="status">
          {external ? "Investigator abstained: " : "Mock abstained: "}
          {external ? "the available redacted evidence was insufficient; no hypotheses were generated." :
          (draft.abstention_reason === "unsupported_mock_context"
            ? "no applicable mock template; this does not assess the quality of the real evidence."
            : "insufficient evidence for this mock template.")}
        </p>
      )}
      <h5>Observed evidence · canonical safe records</h5>
      {result.observed_evidence.length ? (
        result.observed_evidence.map((record) => (
          <div key={record.ref}>
            <strong>{record.ref}</strong>
            <Source record={record} />
          </div>
        ))
      ) : (
        <p>No observed records selected.</p>
      )}
      <h5>{external ? "Possible hypotheses · unverified" : "Possible hypotheses · mock templates"}</h5>
      {draft.hypotheses.length ? (
        draft.hypotheses.map((h) => (
          <section className="investigator-hypothesis" key={h.id}>
            <p>
              <strong>{h.id} · Unverified hypothesis</strong>
            </p>
            <p>{h.statement}</p>
            <h6>Supporting evidence</h6>
            {citations(h.supporting_refs)}
            <h6>Weakening evidence</h6>
            {h.weakening_refs.length ? (
              citations(h.weakening_refs)
            ) : (
              <p>
                {external ? "No weakening references selected; this does not establish their absence." : "No weakening references selected by this mock; this does not establish their absence."}
              </p>
            )}
          </section>
        ))
      ) : (
        <p>No hypotheses generated.</p>
      )}
      <h5>Missing evidence</h5>
      {draft.missing_evidence.map((m) => (
        <div key={m.id}>
          <p>
            {m.id}: {m.question}
          </p>
          {citations(m.motivating_refs)}
        </div>
      ))}
      <h5>Suggested experiments · not executed</h5>
      {draft.experiments.map((x) => (
        <section key={x.id}>
          <p>{x.action}</p>
          <p>Collect: {x.measurements_to_collect.join("; ")}</p>
          <p>{x.outcome_supporting_hypothesis}</p>
          <p>{x.outcome_weakening_hypothesis}</p>
          {citations(x.motivating_refs)}
        </section>
      ))}
      <h5>Limitations</h5>
      {"limitations" in draft && draft.limitations.map(l => <p className="note" key={l}>{l}</p>)}
      {result.limitations.map((l) => (
        <p className="note" key={l}>
          {l}
        </p>
      ))}
      <p className="note">
        Context flags: {result.context_limitations.map(human).join(" · ")}
      </p>
      </>}
    </div>
  );
}

export function Investigator({
  sessionId,
  findingId,
  onNavigate,
}: {
  sessionId: string;
  findingId: string;
  onNavigate: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [cap, setCap] = useState<InvestigatorCapabilities>();
  const [preview, setPreview] = useState<InvestigatorContextPreview>();
  const [result, setResult] = useState<InvestigatorResult>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const version = useRef(0);
  const identity = `${sessionId}:${findingId}`;
  const currentIdentity = useRef(identity);
  currentIdentity.current = identity;
  const [stateIdentity, setStateIdentity] = useState(identity);
  const disclosure = useId();
  useEffect(() => {
    version.current += 1;
    request.current?.abort();
    setOpen(false);
    setCap(undefined);
    setPreview(undefined);
    setResult(undefined);
    setBusy(false);
    setError("");
    setStateIdentity(identity);
    return () => {
      version.current += 1;
      request.current?.abort();
    };
  }, [identity]);

  async function run(action: "capabilities" | "preview" | "generate") {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const token = ++version.current;
    const same = () =>
      version.current === token &&
      currentIdentity.current === identity &&
      !controller.signal.aborted;
    setBusy(true);
    setError("");
    if (action === "preview") {
      setPreview(undefined);
      setResult(undefined);
    }
    try {
      if (action === "capabilities") {
        const data = await api.investigatorCapabilities(controller.signal);
        if (same()) setCap(data);
      } else if (action === "preview") {
        const data = await api.investigatorPreview(
          sessionId,
          { finding_id: findingId },
          controller.signal,
        );
        if (same()) setPreview(data);
      } else if (preview) {
        setResult(undefined);
        const data = await api.investigatorGenerate(
          sessionId,
          { finding_id: findingId, context_digest: preview.context_digest },
          controller.signal,
        );
        if (same()) setResult(data);
      }
    } catch (e) {
      if (same()) {
        if (e instanceof InvestigatorRequestError && e.status === 409)
          setPreview(undefined);
        setError(
          e instanceof InvestigatorRequestError
            ? e.message
            : "Investigator request unavailable. Existing investigation remains usable.",
        );
      }
    } finally {
      if (same()) setBusy(false);
    }
  }
  function toggle() {
    if (open) {
      version.current += 1;
      request.current?.abort();
      setBusy(false);
      setOpen(false);
    } else {
      setCap(undefined);
      setPreview(undefined);
      setResult(undefined);
      setOpen(true);
      void run("capabilities");
    }
  }
  const visible = open && stateIdentity === identity;
  return (
    <section
      className="investigator-section"
      aria-label="AI Failure Investigator"
    >
      <button
        type="button"
        aria-expanded={visible}
        aria-controls={disclosure}
        onClick={toggle}
      >
        AI Failure Investigator
      </button>
      <p className="note">{cap?.mode === "openai" ? "OpenAI · Experimental" : cap?.mode === "mock" ? "Mock integration only · no LLM" : "Explicit preview and generation only"}</p>
      <div id={disclosure} hidden={!visible}>
        {mockMode && (
          <p className="note">
            Static data-mock mode has no investigator generation. Use the local
            API with explicit mock-provider enablement.
          </p>
        )}
        <p>
          <strong>
            {cap?.mode === "openai" ? "OpenAI · Experimental" : cap?.mode === "mock"
              ? "Mock / Development Mode"
              : "Disabled / Preview only"}
          </strong>
        </p>
        <p className="note">
          {cap?.mode === "openai"
            ? "The safe redacted context will be sent to OpenAI only when you explicitly generate. Availability reflects local configuration, not verified connectivity. Findings and ML analysis remain unchanged."
            : cap?.mode === "mock"
              ? "Deterministic mock/test output only. No LLM is called. This validates integration mechanics, not real-model grounding. Findings and ML analysis remain unchanged."
              : "Generation is disabled until an investigator mode is explicitly enabled."}
        </p>
        {cap && !cap.generation_available && (
          <p>
            Investigator generation is disabled or unavailable. A safe context
            preview can still be requested in API mode.
          </p>
        )}
        {!cap && !busy && (
          <button onClick={() => void run("capabilities")}>
            Retry investigator availability
          </button>
        )}
        <div className="investigator-actions">
          <button
            disabled={busy || !cap || mockMode}
            onClick={() => void run("preview")}
          >
            Preview safe context
          </button>
          <button
            disabled={
              busy ||
              !preview ||
              !cap?.generation_available ||
              (cap?.mode !== "mock" && cap?.mode !== "openai") || mockMode
            }
            onClick={() => void run("generate")}
          >
            {cap?.mode === "openai" ? "Send safe context to OpenAI and generate" : "Generate mock investigation"}
          </button>
          {busy && (
            <button
              onClick={() => {
                version.current += 1;
                request.current?.abort();
                setBusy(false);
                setError(cap?.mode === "openai" ? "Request cancelled locally. Provider processing or billing may continue." : "Request cancelled.");
              }}
            >
              Cancel investigator request
            </button>
          )}
        </div>
        {busy && <p role="status">Loading investigator request…</p>}
        {error && <p role="alert">{error}</p>}
        {preview && (
          <details>
            <summary>Inspect safe context preview</summary>
            <p className="note">
              {preview.context.coverage.included_turn_count} of{" "}
              {preview.context.coverage.total_turn_count} turns included;
              redaction and partial-context limits apply.
            </p>
            <pre>{JSON.stringify(preview.context, null, 2)}</pre>
          </details>
        )}
        {result && (
          <InvestigatorOutput result={result} onNavigate={onNavigate} />
        )}
      </div>
    </section>
  );
}
