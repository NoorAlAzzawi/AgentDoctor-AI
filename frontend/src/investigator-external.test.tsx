import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { api, InvestigatorRequestError } from "./data";
import { Investigator, InvestigatorOutput } from "./investigator";
import type { InvestigatorExternalCapabilities, InvestigatorExternalResult, InvestigatorContextPreview } from "./types";
import fixture from "../../contracts/examples/investigator-result.external.synthetic.json";
import previewJSON from "../../contracts/examples/investigator-context.json";
const result = fixture.result as InvestigatorExternalResult;
const preview = previewJSON as InvestigatorContextPreview;
const cap: InvestigatorExternalCapabilities = {
  mode:"openai", generation_available:true, external_generation_available:true,
  provider_label:"OpenAI · Experimental", model_label:"gpt-5.4-2026-03-05",
  availability:"configured_not_connectivity_verified", context_schema_version:"investigator-context-v1",
  output_schema_version:"investigator-external-output-v2",
};
const panel=(findingId="selected")=><Investigator sessionId="session" findingId={findingId} onNavigate={vi.fn()}/>;
const generate=()=>screen.getByRole("button",{name:"Send safe context to OpenAI and generate"});
afterEach(()=>vi.restoreAllMocks());
beforeEach(()=>{
  vi.spyOn(api,"investigatorCapabilities").mockResolvedValue(cap);
  vi.spyOn(api,"investigatorPreview").mockResolvedValue(preview);
  vi.spyOn(api,"investigatorGenerate").mockResolvedValue(result);
});
async function prepare(){
  fireEvent.click(screen.getByRole("button",{name:"AI Failure Investigator"}));
  await waitFor(()=>expect(screen.getByRole("button",{name:"Preview safe context"})).toBeEnabled());
  expect(api.investigatorGenerate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button",{name:"Preview safe context"}));
  await waitFor(()=>expect(generate()).toBeEnabled());
}
it("requires separate preview/external action and truthful labels without automatic generation",async()=>{
  render(panel());expect(api.investigatorCapabilities).not.toHaveBeenCalled();
  expect(api.investigatorPreview).not.toHaveBeenCalled();await prepare();
  expect(screen.getAllByText("OpenAI · Experimental").length).toBeGreaterThan(0);
  expect(screen.getByText(/safe redacted context will be sent to OpenAI/)).toBeVisible();
  expect(screen.queryByText(/No LLM is called|Mock \/ Development Mode|Mock integration only/)).not.toBeInTheDocument();
  fireEvent.click(generate());expect(await screen.findByText("AI-generated · Requires review")).toBeVisible();
  expect(screen.getAllByText(/Citation validity does not establish entailment/).length).toBeGreaterThan(0);
  expect(screen.getByRole("heading",{name:"Possible hypotheses · unverified"})).toBeVisible();
  expect(screen.queryByText(/integration-test output, not real AI reasoning/)).not.toBeInTheDocument();
  expect(document.querySelector(".investigator-hypothesis .badge")).toBeNull();
  expect(api.investigatorGenerate).toHaveBeenCalledTimes(1);
});
it("preserves canonical citation navigation and reference-only records",()=>{
  const navigate=vi.fn();render(<InvestigatorOutput result={result} onNavigate={navigate}/>);
  const event=result.citations.find(c=>c.navigation?.event_id)!;
  fireEvent.click(screen.getAllByRole("button",{name:`Open source ${event.ref}`})[0]);
  expect(navigate).toHaveBeenCalledWith(event.navigation!.event_id);
  const reference=result.citations.find(c=>!c.navigation)!;
  expect(screen.queryByRole("button",{name:`Open source ${reference.ref}`})).not.toBeInTheDocument();
});
it("distinguishes provider refusal from abstention and errors",()=>{
  render(<InvestigatorOutput result={{...result,status:"provider_refused",investigation:null,observed_evidence:[],citations:[]}} onNavigate={vi.fn()}/>);
  expect(screen.getByRole("status")).toHaveTextContent("OpenAI declined this request");
  expect(screen.queryByText(/abstained/)).not.toBeInTheDocument();
  expect(screen.queryByRole("heading",{name:/Possible hypotheses/})).not.toBeInTheDocument();
  expect(screen.getByRole("heading",{name:"Limitations"})).toBeVisible();
});
it("renders external abstention without mock wording",()=>{
  const abstained={...result,investigation:{...result.investigation!,outcome:"abstained" as const,abstention_reason:"insufficient_evidence" as const,hypotheses:[],missing_evidence:[],experiments:[]}};
  render(<InvestigatorOutput result={abstained} onNavigate={vi.fn()}/>);
  expect(screen.getByRole("status")).toHaveTextContent("Investigator abstained");
  expect(screen.getByText("No hypotheses generated.")).toBeVisible();
  expect(screen.queryByText(/Mock abstained/)).not.toBeInTheDocument();
});
it("handles unavailable external mode without generation",async()=>{
  vi.mocked(api.investigatorCapabilities).mockResolvedValue({...cap,generation_available:false,external_generation_available:false,availability:"unavailable"});
  render(panel());fireEvent.click(screen.getByRole("button",{name:"AI Failure Investigator"}));
  await screen.findByText(/generation is disabled or unavailable/);
  expect(generate()).toBeDisabled();expect(api.investigatorGenerate).not.toHaveBeenCalled();
});
it.each([429,502,503,504])("handles %s without fallback or automatic retry",async status=>{
  vi.mocked(api.investigatorGenerate).mockRejectedValue(new InvestigatorRequestError(status));
  render(panel());await prepare();fireEvent.click(generate());expect(await screen.findByRole("alert")).toBeVisible();
  expect(api.investigatorGenerate).toHaveBeenCalledTimes(1);
  expect(screen.queryByText("AI-generated · Requires review")).not.toBeInTheDocument();
});
it("cancels locally, disables duplicate generation, ignores late response",async()=>{
  let resolve!:(r:InvestigatorExternalResult)=>void;
  vi.mocked(api.investigatorGenerate).mockImplementation(()=>new Promise(r=>{resolve=r;}));
  render(panel());await prepare();fireEvent.click(generate());expect(generate()).toBeDisabled();
  const signal=vi.mocked(api.investigatorGenerate).mock.calls[0][2]!;
  fireEvent.click(screen.getByRole("button",{name:"Cancel investigator request"}));
  expect(signal.aborted).toBe(true);expect(screen.getByRole("alert")).toHaveTextContent("billing may continue");
  await act(async()=>resolve(result));expect(screen.queryByText("AI-generated · Requires review")).not.toBeInTheDocument();
});
it("clears stale external responses on finding navigation",async()=>{
  let resolve!:(r:InvestigatorExternalResult)=>void;
  vi.mocked(api.investigatorGenerate).mockImplementation(()=>new Promise(r=>{resolve=r;}));
  const view=render(panel());await prepare();fireEvent.click(generate());view.rerender(panel("another"));
  await act(async()=>resolve(result));
  expect(screen.getByRole("button",{name:"AI Failure Investigator"})).toHaveAttribute("aria-expanded","false");
  expect(screen.queryByText("AI-generated · Requires review")).not.toBeInTheDocument();
});
