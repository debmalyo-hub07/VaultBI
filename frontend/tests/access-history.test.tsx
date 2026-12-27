import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AccessHistory } from "@/components/admin/AccessHistory";
import { bodies, button, fill, pass, reply } from "./auth-fixtures";

const path = "/api/admin/admin/access-history";
const entry = {
  id: "membership/one", at: "2026-05-01T12:00:00Z", action: "Approved", actor: "Reviewer",
  actor_id: "a", member_id: "m", member: "Analyst", previous: "pending", current: "approved",
  reason: "Reviewed role", revision: 1,
};
const next = { key: entry.id, at: entry.at };
const empty = { events: [], next: null };

test("navigates by cursor and resets pagination when filtering by person", async () => {
  reply(path, { events: [entry], next });
  reply(path, { events: [{ ...entry, action: "Reopened" }], next: null });
  reply(path, { events: [entry], next });
  reply(path, empty);
  render(<AccessHistory />);
  await screen.findByText("Approved");
  fireEvent.click(screen.getByText("Decision reason"));
  expect(screen.getByText("Reviewed role")).toBeVisible();
  fireEvent.click(button("Older"));
  await screen.findByText("Reopened");
  expect(bodies(path)[1]).toEqual({ cursor: next });
  fireEvent.click(button("Newer"));
  await screen.findByText("Approved");
  fireEvent.click(button("Analyst"));
  await screen.findByText("No matching activity.");
  expect(bodies(path)[3]).toEqual({ member_id: "m" });
});

test("recovers from load failure and combines search with failed email filter", async () => {
  reply(path, {}, 503);
  reply(path, empty);
  reply(path, empty);
  render(<AccessHistory />);
  await screen.findByRole("alert");
  fireEvent.click(button("Refresh history"));
  await screen.findByText("No matching activity.");
  fill("Search history", "invite");
  fill("Activity type", "failed");
  await waitFor(() => expect(bodies(path)[2]).toEqual({ search: "invite", failed_only: true }));
  await screen.findByText("No matching activity.");
});

test("confirms a retry, clears the password on rejection and fetches updated receipts", async () => {
  const retry = path + "/attempt/retry";
  reply(path, { events: [{ ...entry, action: "Email invite", current: "failed", retry_id: "attempt" }] });
  reply(retry, { detail: "Check password" }, 403);
  reply(retry, { delivery: "submitted" });
  reply(path, empty);
  render(<AccessHistory />);
  await screen.findByText("Email invite");
  fireEvent.click(button("Retry email"));
  fill("Current password", pass);
  fireEvent.click(button("Confirm retry"));
  await screen.findByText("Check password");
  fireEvent.click(button("Retry email"));
  expect(screen.getByLabelText("Current password")).toHaveValue("");
  fill("Current password", pass);
  fireEvent.click(button("Confirm retry"));
  await screen.findByText("Retry submitted to the email provider.");
  await screen.findByText("No matching activity.");
  expect(bodies(retry)).toEqual([{ password: pass }, { password: pass }]);
  expect(JSON.stringify(bodies(path))).not.toContain(pass);
});
