import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AdminInvitations } from "@/components/admin/AdminInvitations";
import { address, bodies, button, fill, pass, reply, request } from "./auth-fixtures";

const invites = "/api/admin/admin/invitations";
const users = "/api/admin/admin/users";
const member = { user_id: "member", email: address, username: "Analyst", role: "finance_analyst",
  is_active: true, is_verified: true };
const self = { ...member, user_id: "self", role: "admin", username: "Owner" };
const reason = "Synthetic onboarding";
const confirm = "Confirm your current password";

function list(status = "pending", accounts = [self, member]) {
  reply(invites, { invitations: [{ id: "sample", email: address, status, reason, expires_at: "2027-01-01T00:00:00Z" }] });
  reply(users, { users: accounts });
}

async function show() {
  render(<AdminInvitations adminUserId="self" />);
  await screen.findByText("pending");
}

it("restricts the picker to verified, active non-admin recipients and resets confirmation on search", async () => {
  list("pending", [self, member, { ...member, user_id: "inactive", is_active: false },
    { ...member, user_id: "pending", is_verified: false }]);
  await show();
  const picker = screen.getByRole("combobox", { name: "Account" });
  expect(picker.querySelectorAll("option")).toHaveLength(2);
  fireEvent.change(picker, { target: { value: "member" } });
  fill(confirm, pass);
  fill(/Find by username/, "missing");
  expect(picker).toHaveValue("");
  expect(screen.getByLabelText(confirm)).toHaveValue("");
  expect(button("Issue admin invitation")).toBeDisabled();
  expect(screen.queryByText("Remove admin access")).toBeNull();
});

it("issues an invitation for the selected ID and clears the password after success", async () => {
  list();
  await show();
  fireEvent.change(screen.getByRole("combobox", { name: "Account" }), { target: { value: "member" } });
  fill("Audit reason", reason);
  fill(confirm, pass);
  reply(invites, { id: "new" }, 201);
  list("pending", [self]);
  fireEvent.click(button("Issue admin invitation"));
  expect(await screen.findByText("Invitation sent.")).toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText(confirm)).toHaveValue(""));
  expect(button("Issue admin invitation")).toBeDisabled();
  expect(request).toHaveBeenCalledWith(invites, expect.objectContaining({
    method: "POST", body: JSON.stringify({ target_user_id: "member", reason, password: pass }),
  }));
});

it("clears credentials on recipient changes and recovers from an invitation error", async () => {
  list();
  await show();
  fill(confirm, pass);
  fireEvent.change(screen.getByRole("combobox", { name: "Recipient type" }), { target: { value: "new" } });
  expect(screen.getByLabelText(confirm)).toHaveValue("");
  fill("Recipient email", address);
  fill("Audit reason", reason);
  fill(confirm, pass);
  fill("Recipient email", "next@example.test");
  expect(screen.getByLabelText(confirm)).toHaveValue("");
  fill(confirm, pass);
  reply(invites, { detail: "Delivery unavailable" }, 503);
  fireEvent.click(button("Issue admin invitation"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Delivery unavailable");
  expect(screen.getByLabelText(confirm)).toHaveValue("");
  expect(screen.getByLabelText("Recipient email")).toHaveValue("next@example.test");
});

it.each(["Resend", "Revoke"])("requires explicit confirmation for %s and allows cancellation", async action => {
  list();
  await show();
  const path = invites + "/sample/" + action.toLowerCase();
  fireEvent.click(button(action));
  fireEvent.click(button("Cancel"));
  expect(bodies(path)).toEqual([]);
  fireEvent.click(button(action));
  fireEvent.change(screen.getAllByLabelText(confirm)[1], { target: { value: pass } });
  reply(path, { status: "ok" });
  list(action === "Revoke" ? "revoked" : "pending");
  fireEvent.click(button("Confirm"));
  expect(await screen.findByText(action === "Revoke" ? "Invitation revoked." : "Replacement invitation issued.")).toBeInTheDocument();
  expect(bodies(path)).toEqual([{ password: pass }]);
});

it("retains the confirmation after a refused removal but discards the password", async () => {
  list("pending", [self, { ...self, user_id: "other", username: "Other" }]);
  await show();
  fireEvent.click(button("Remove admin access"));
  const input = screen.getAllByLabelText(confirm)[1];
  fireEvent.change(input, { target: { value: pass } });
  reply(users + "/other/remove-admin-access", { detail: "Removal refused" }, 403);
  fireEvent.click(button("Confirm"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Removal refused");
  expect(input).toHaveValue("");
  expect(button("Cancel")).toBeEnabled();
});
