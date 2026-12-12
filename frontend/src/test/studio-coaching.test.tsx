import { fireEvent, render, screen } from "@testing-library/react";
import { StudioCoaching } from "@/components/admin/StudioCoaching";
import { fetchStudioGuidance, fetchStudioSources, saveStudioGuidance, transitionStudioGuidance } from "@/lib/api-client";
import type { StudioFixture, StudioGuidance } from "@/lib/types";

jest.mock("@/lib/api-client", () => ({
  fetchStudioGuidance: jest.fn(), fetchStudioSources: jest.fn(),
  saveStudioGuidance: jest.fn(), transitionStudioGuidance: jest.fn(),
}));

const fixture: StudioFixture = {
  id: "settled-usd-week", name: "Weekly settlement", view: "bi_views.v_bi_txn_summary",
  question: "What was the settled USD volume?", matching_terms: "settled payment volume",
  instruction: "Use settled captures and sales.", template: "SELECT currency, SUM(gross_amount_minor) AS gpv_minor",
  expected_minor: 10_942_050, date_range: "Nov 2–8, 2026", currency: "USD", allowed_roles: ["admin", "finance_analyst"],
};

beforeEach(() => {
  jest.clearAllMocks();
  jest.mocked(fetchStudioGuidance).mockResolvedValue({ guidance: [], fixtures: [fixture] });
  jest.mocked(fetchStudioSources).mockResolvedValue([]);
});

it("requires a saved, passing revision and an explicit publish action", async () => {
  jest.mocked(saveStudioGuidance).mockImplementation(async (draft) => ({
    ...draft, guidance_id: "test-id", revision: 1, state: "draft", evaluation: null,
    evaluated_at: null, published_at: null, updated_at: "2026-11-10T00:00:00Z",
  }));
  jest.mocked(transitionStudioGuidance).mockImplementation(async (row, action) => {
    if (action === "publish") return { ...row, state: "published", published_at: row.updated_at };
    const evaluated: StudioGuidance = {
      ...row, state: "evaluated", evaluated_at: row.updated_at,
      evaluation: {
        passed: true, roles: [{ role: "finance_analyst", selected: true, view_permitted: true, result: "passed" }],
        cases: [{ name: "Reference week", expected_minor: 10_942_050, actual_minor: 10_942_050, result: "passed" }],
      },
    };
    return evaluated;
  });

  render(<StudioCoaching />);
  expect(await screen.findByRole("button", { name: "Publish guidance" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Run synthetic evaluation" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Save draft" }));
  expect(await screen.findByText("Draft saved. Run its synthetic evaluation.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Publish guidance" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Run synthetic evaluation" }));
  expect(await screen.findByRole("heading", { name: "Evaluation passed" })).toBeInTheDocument();
  expect(transitionStudioGuidance).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Publish guidance" }));
  expect(await screen.findByText("Guidance published for its selected roles.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Retire published guidance" })).toBeInTheDocument();
});
