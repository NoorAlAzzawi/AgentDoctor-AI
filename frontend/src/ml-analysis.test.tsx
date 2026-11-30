import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { api } from "./data";
import { MLAnalysisPanel, MLBehavioralAnalysis } from "./ml-analysis";
import { Investigation } from "./main";
import type {
  MLAnalysisAvailable,
  MLAnalysisUnavailable,
  Session,
  FindingsResponse,
} from "./types";
import s10 from "../public/mock/s10-recommended-correction-control.ml-analysis.json";
import s08 from "../public/mock/s08-nano-role-confounded-end-call.ml-analysis.json";
import session from "../public/mock/s10-recommended-correction-control.session.json";
import findings from "../public/mock/s10-recommended-correction-control.findings.json";

afterEach(() => vi.restoreAllMocks());
const scored = s10 as MLAnalysisAvailable;
const unavailable: MLAnalysisUnavailable = {
  status: "unavailable",
  session_id: session.id,
  experimental: true,
  reason: "unusable_reference",
  message: "ML behavioral analysis is unavailable for this reference snapshot.",
  caveats: scored.caveats,
};

describe("experimental ML behavioral analysis", () => {
  it("renders actual API score, rank, reference values and interpretation limits", async () => {
    vi.spyOn(api, "mlAnalysis").mockResolvedValue(scored);
    render(<MLBehavioralAnalysis sessionId={session.id} />);
    expect(await screen.findByText("0.714")).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "ML Behavioral Analysis" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Experimental")).toBeInTheDocument();
    expect(screen.getByText("1 of 11")).toBeInTheDocument();
    expect(
      screen.getByText(/not a probability of failure/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/A high unusualness score does not establish/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Deterministic findings remain the source of truth/),
    ).toBeInTheDocument();
    expect(screen.getAllByText(/Rankings may change/).length).toBeGreaterThan(
      0,
    );
    const response = screen
      .getByRole("heading", { name: "Response latency" })
      .closest("article")!;
    expect(within(response).getByText("10.66 s")).toBeInTheDocument();
    expect(within(response).getByText("1.33 s")).toBeInTheDocument();
    expect(within(response).getByText("1.12 s – 10.66 s")).toBeInTheDocument();
    expect(
      within(response).getByText("Samples: 8/10 valid / eligible"),
    ).toBeInTheDocument();
    expect(
      within(response).getByText(/Some eligible measurements are missing/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Descriptive unusual measurements are not causal explanations or exact model attribution.",
      ),
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByText("Additional measurements & reference details"),
    );
    expect(
      screen.getByRole("heading", { name: "Interrupted agent turn share" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(/%|high risk|failure risk|severity|confidence/i),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("heading", {
        name: /probability|risk|severity|faulty|failed|anomalous/i,
      }),
    ).not.toBeInTheDocument();
  });

  it("makes single-turn measurement support explicit without classifying the score", () => {
    render(<MLAnalysisPanel analysis={s08 as MLAnalysisAvailable} />);
    expect(
      screen.getAllByText(/Limited measurement support/).length,
    ).toBeGreaterThan(0);
    expect(
      screen.getAllByText("Samples: 1/1 valid / eligible").length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("2 of 11")).toBeInTheDocument();
  });

  it("handles explicit unavailability without manufacturing a score or rank", async () => {
    vi.spyOn(api, "mlAnalysis").mockResolvedValue(unavailable);
    render(<MLBehavioralAnalysis sessionId={session.id} />);
    expect(await screen.findByText(unavailable.message)).toBeInTheDocument();
    expect(
      screen.getByText("No score or rank is available."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Reference-cohort rank")).not.toBeInTheDocument();
  });

  it("loads independently and supports retry after a request error", async () => {
    const request = vi
      .spyOn(api, "mlAnalysis")
      .mockRejectedValueOnce(new Error("offline"))
      .mockResolvedValue(scored);
    render(<MLBehavioralAnalysis sessionId={session.id} />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Loading experimental measurements",
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Retry ML analysis" }),
    );
    expect(await screen.findByText("0.714")).toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("ignores stale responses when navigating to another session", async () => {
    let resolve!: (v: MLAnalysisAvailable) => void;
    vi.spyOn(api, "mlAnalysis")
      .mockImplementationOnce(
        () =>
          new Promise((r) => {
            resolve = r;
          }),
      )
      .mockResolvedValue(s08 as MLAnalysisAvailable);
    const view = render(<MLBehavioralAnalysis sessionId={session.id} />);
    view.rerender(<MLBehavioralAnalysis sessionId={s08.session_id} />);
    expect(await screen.findByText("2 of 11")).toBeInTheDocument();
    resolve(scored);
    expect(screen.queryByText("1 of 11")).not.toBeInTheDocument();
  });

  it("keeps Investigation transcript, findings and evidence navigation usable when ML is unavailable", async () => {
    vi.spyOn(api, "session").mockResolvedValue(session as Session);
    vi.spyOn(api, "findings").mockResolvedValue(findings as FindingsResponse);
    vi.spyOn(api, "mlAnalysis").mockResolvedValue(unavailable);
    render(
      <MemoryRouter initialEntries={[`/sessions/${session.id}`]}>
        <Routes>
          <Route path="/sessions/:id" element={<Investigation />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(
      await screen.findByRole("heading", { name: "Conversation" }),
    ).toBeInTheDocument();
    expect(await screen.findByText(unavailable.message)).toBeInTheDocument();
    const finding = findings.findings.find(
      (f) => f.detector === "endpointing_timeout",
    )!;
    const card = screen.getByText(finding.title).closest("article")!;
    fireEvent.click(
      within(card).getByRole("button", { name: /View investigation/ }),
    );
    const reference = within(card)
      .getAllByRole("button")
      .find((button) => button.textContent?.includes("End-of-turn delay at"))!;
    fireEvent.click(reference);
    const target = finding.evidence.find((e) => e.turn_id)!.turn_id;
    expect(document.getElementById(`evidence-${target}`)).toHaveClass(
      "highlight",
    );
  });

  it("preserves nulls and surfaces imputation and undefined deviation", () => {
    const changed = structuredClone(scored);
    const measurement = {
      ...changed.measurements[0],
      value: null,
      robust_deviation: null,
      valid_sample_count: 0,
      imputed_for_model: true,
    };
    changed.unusual_measurements = [measurement];
    render(<MLAnalysisPanel analysis={changed} />);
    const card = screen
      .getByRole("heading", { name: "Response latency" })
      .closest("article")!;
    expect(within(card).getByText("n/a")).toBeInTheDocument();
    expect(
      within(card).getByText(/model used the reference median/),
    ).toBeInTheDocument();
    expect(within(card).getByText("Robust deviation: n/a")).toBeInTheDocument();
  });

  it("uses generated mock data without deriving a score in the browser", async () => {
    vi.resetModules();
    vi.stubEnv("VITE_USE_MOCKS", "true");
    const fetcher = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue({ ok: true, json: async () => scored } as Response);
    try {
      const { api: mockApi } = await import("./data");
      expect(await mockApi.mlAnalysis(session.id)).toEqual(scored);
      expect(fetcher).toHaveBeenCalledWith(
        `/mock/${session.id}.ml-analysis.json`,
      );
    } finally {
      vi.unstubAllEnvs();
    }
  });
});
