import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api, InvestigatorRequestError } from "./data";
import { Investigator, InvestigatorOutput } from "./investigator";
import { Investigation } from "./main";
import type {
  InvestigatorCapabilities,
  InvestigatorContextPreview,
  InvestigatorResult,
  Session,
  FindingsResponse,
  MLAnalysis,
} from "./types";
import previewJSON from "../../contracts/examples/investigator-context.json";
import resultJSON from "../../contracts/examples/investigator-result.mock.json";
import abstainedJSON from "../../contracts/examples/investigator-abstained.mock.json";
import source from "../public/mock/s09-recommended-closing-policy.session.json";
import sourceFindings from "../public/mock/s09-recommended-closing-policy.findings.json";
import ml from "../public/mock/s09-recommended-closing-policy.ml-analysis.json";

const preview = previewJSON as InvestigatorContextPreview;
const result = resultJSON as InvestigatorResult;
const capabilities: InvestigatorCapabilities = {
  mode: "mock",
  generation_available: true,
  external_generation_available: false,
  context_schema_version: "investigator-context-v1",
  output_schema_version: "investigator-output-v1",
};
const findingId = sourceFindings.findings[0].id;
afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(api, "investigatorCapabilities").mockResolvedValue(capabilities);
  vi.spyOn(api, "investigatorPreview").mockResolvedValue(preview);
  vi.spyOn(api, "investigatorGenerate").mockResolvedValue(result);
});
function open() {
  fireEvent.click(
    screen.getByRole("button", { name: "AI Failure Investigator" }),
  );
}
async function prepare() {
  open();
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Preview safe context" }),
    ).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole("button", { name: "Preview safe context" }));
  await waitFor(() =>
    expect(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    ).toBeEnabled(),
  );
}
function panel(onNavigate = vi.fn()) {
  return (
    <Investigator
      sessionId={source.id}
      findingId={findingId}
      onNavigate={onNavigate}
    />
  );
}

describe("mock investigator interaction", () => {
  it("starts collapsed and makes no automatic investigator requests", () => {
    render(panel());
    expect(
      screen.getByRole("button", { name: "AI Failure Investigator" }),
    ).toHaveAttribute("aria-expanded", "false");
    expect(api.investigatorCapabilities).not.toHaveBeenCalled();
    expect(api.investigatorPreview).not.toHaveBeenCalled();
    expect(api.investigatorGenerate).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("button", { name: "Generate mock investigation" }),
    ).not.toBeInTheDocument();
  });
  it("requires separate explicit preview and generate actions, and labels mock output", async () => {
    const navigate = vi.fn();
    render(panel(navigate));
    open();
    expect(
      await screen.findByText("Mock / Development Mode"),
    ).toBeInTheDocument();
    expect(api.investigatorPreview).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Preview safe context" }),
      ).toBeEnabled(),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Preview safe context" }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Generate mock investigation" }),
      ).toBeEnabled(),
    );
    expect(api.investigatorGenerate).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    expect(
      await screen.findByText("AI-generated · Requires review"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/integration-test output, not real AI reasoning/),
    ).toBeInTheDocument();
    expect(api.investigatorGenerate).toHaveBeenCalledWith(
      source.id,
      { finding_id: findingId, context_digest: preview.context_digest },
      expect.any(AbortSignal),
    );
    for (const name of [
      /Observed evidence/,
      /Possible hypotheses/,
      /Missing evidence/,
      /Suggested experiments/,
      /^Limitations$/,
    ])
      expect(screen.getByRole("heading", { name })).toBeInTheDocument();
    expect(
      screen.getAllByRole("heading", { name: "Supporting evidence" }),
    ).toHaveLength(2);
    expect(
      screen.getAllByRole("heading", { name: "Weakening evidence" }),
    ).toHaveLength(2);
    const event = result.citations.find((c) => c.navigation?.event_id)!;
    fireEvent.click(
      screen.getAllByRole("button", { name: `Open source ${event.ref}` })[0],
    );
    expect(navigate).toHaveBeenCalledWith(event.navigation!.event_id);
    const turn = result.citations.find((c) => c.navigation?.turn_id)!;
    fireEvent.click(
      screen.getAllByRole("button", { name: `Open source ${turn.ref}` })[0],
    );
    expect(navigate).toHaveBeenCalledWith(turn.navigation!.turn_id);
    const config = result.citations.find((c) => !c.navigation)!;
    expect(
      screen.queryByRole("button", { name: `Open source ${config.ref}` }),
    ).not.toBeInTheDocument();
    expect(screen.getAllByText(/reference only/).length).toBeGreaterThan(0);
  });
  it.each(["disabled", "mock"] as const)(
    "handles %s availability without fabricated generation",
    async (mode) => {
      vi.mocked(api.investigatorCapabilities).mockResolvedValue({
        ...capabilities,
        mode,
        generation_available: false,
      });
      render(panel());
      open();
      expect(
        await screen.findByText(/generation is disabled or unavailable/),
      ).toBeInTheDocument();
      expect(
        screen.getByRole("button", { name: "Generate mock investigation" }),
      ).toBeDisabled();
      expect(api.investigatorGenerate).not.toHaveBeenCalled();
    },
  );
  it("requires a new preview after stale context and never silently falls back", async () => {
    vi.mocked(api.investigatorGenerate).mockRejectedValue(
      new InvestigatorRequestError(409),
    );
    render(panel());
    await prepare();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Context changed. Preview context again.",
    );
    expect(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    ).toBeDisabled();
    expect(
      screen.queryByText("AI-generated · Requires review"),
    ).not.toBeInTheDocument();
  });
  it("renders safe provider errors without raw payloads", async () => {
    vi.mocked(api.investigatorGenerate).mockRejectedValue(
      new InvestigatorRequestError(502),
    );
    render(panel());
    await prepare();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Investigator request failed.",
    );
    expect(
      screen.queryByText("AI-generated · Requires review"),
    ).not.toBeInTheDocument();
  });
  it("handles capability and privacy preview failures without generation", async () => {
    vi.mocked(api.investigatorCapabilities)
      .mockRejectedValueOnce(new Error("PRIVATE_SENTINEL"))
      .mockResolvedValue(capabilities);
    vi.mocked(api.investigatorPreview).mockRejectedValue(
      new InvestigatorRequestError(422),
    );
    render(panel());
    open();
    fireEvent.click(
      await screen.findByRole("button", {
        name: "Retry investigator availability",
      }),
    );
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Preview safe context" }),
      ).toBeEnabled(),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Preview safe context" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Safe investigator context is unavailable.",
    );
    expect(screen.queryByText("PRIVATE_SENTINEL")).not.toBeInTheDocument();
    expect(api.investigatorGenerate).not.toHaveBeenCalled();
  });
  it("ignores stale results when the selected finding changes", async () => {
    let resolve!: (result: InvestigatorResult) => void;
    vi.mocked(api.investigatorGenerate).mockImplementation(
      () =>
        new Promise((r) => {
          resolve = r;
        }),
    );
    const view = render(panel());
    await prepare();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    view.rerender(
      <Investigator
        sessionId={source.id}
        findingId="another-finding"
        onNavigate={vi.fn()}
      />,
    );
    await act(async () => {
      resolve(result);
    });
    expect(
      screen.queryByText("AI-generated · Requires review"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "AI Failure Investigator" }),
    ).toHaveAttribute("aria-expanded", "false");
  });
  it("cancels an active request and ignores its eventual response", async () => {
    let resolve!: (result: InvestigatorResult) => void;
    vi.mocked(api.investigatorGenerate).mockImplementation(
      () =>
        new Promise((r) => {
          resolve = r;
        }),
    );
    render(panel());
    await prepare();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    const signal = vi.mocked(api.investigatorGenerate).mock.calls[0][2]!;
    fireEvent.click(
      screen.getByRole("button", { name: "Cancel investigator request" }),
    );
    expect(signal.aborted).toBe(true);
    await act(async () => {
      resolve(result);
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Request cancelled.");
    expect(
      screen.queryByText("AI-generated · Requires review"),
    ).not.toBeInTheDocument();
  });
  it("renders explicit abstention without unsupported hypotheses", () => {
    render(
      <InvestigatorOutput
        result={abstainedJSON as InvestigatorResult}
        onNavigate={vi.fn()}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(
      "no applicable mock template",
    );
    expect(screen.getByText("No hypotheses generated.")).toBeInTheDocument();
  });
  it("renders source text plainly rather than executing HTML", () => {
    const copy = structuredClone(result);
    const record = copy.observed_evidence.find((r) => r.kind === "transcript")!;
    if (record.kind === "transcript")
      record.text = "<img src=x onerror=alert(1)>";
    const { container } = render(
      <InvestigatorOutput result={copy} onNavigate={vi.fn()} />,
    );
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/<img src=x/)).toBeInTheDocument();
  });
  it("keeps deterministic evidence and focus navigation intact after investigator failure", async () => {
    vi.spyOn(api, "session").mockResolvedValue(source as Session);
    vi.spyOn(api, "findings").mockResolvedValue(
      sourceFindings as FindingsResponse,
    );
    vi.spyOn(api, "mlAnalysis").mockResolvedValue(ml as MLAnalysis);
    vi.mocked(api.investigatorGenerate).mockRejectedValue(
      new InvestigatorRequestError(503),
    );
    render(
      <MemoryRouter initialEntries={[`/sessions/${source.id}`]}>
        <Routes>
          <Route path="/sessions/:id" element={<Investigation />} />
        </Routes>
      </MemoryRouter>,
    );
    const heading = await screen.findByRole("heading", {
      name: sourceFindings.findings[0].title,
    });
    const card = heading.closest("article")!;
    fireEvent.click(
      within(card).getByRole("button", { name: /^View investigation/ }),
    );
    await prepare();
    fireEvent.click(
      screen.getByRole("button", { name: "Generate mock investigation" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("unavailable");
    const details = document.getElementById(
      within(card)
        .getByRole("button", { name: /^Hide investigation/ })
        .getAttribute("aria-controls")!,
    )!;
    fireEvent.click(
      within(details).getByRole("button", { name: /end_call dispatched/ }),
    );
    await waitFor(() =>
      expect(document.getElementById("evidence-e053")).toHaveFocus(),
    );
    expect(document.getElementById("evidence-e053")).toHaveClass("highlight");
    expect(sourceFindings.findings).toHaveLength(1);
    expect(sourceFindings.findings[0].status).toBe("confirmed");
  });
  it("uses explicit POST and does not expose raw server errors", async () => {
    vi.mocked(api.investigatorGenerate).mockRestore();
    const read = vi.fn();
    const fetcher = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue({
        ok: false,
        status: 502,
        json: read,
      } as unknown as Response);
    await expect(
      api.investigatorGenerate(source.id, {
        finding_id: findingId,
        context_digest: preview.context_digest,
      }),
    ).rejects.toThrow("Investigator request failed.");
    expect(fetcher).toHaveBeenCalledWith(
      expect.stringContaining(`/sessions/${source.id}/investigator`),
      expect.objectContaining({ method: "POST", cache: "no-store" }),
    );
    expect(read).not.toHaveBeenCalled();
  });
});
