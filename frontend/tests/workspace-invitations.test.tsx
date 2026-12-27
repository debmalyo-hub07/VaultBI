import { fireEvent, render, screen } from "@testing-library/react";
import { MemberInvitationsPanel } from "@/components/admin/MemberInvitationsPanel";
import PendingPage from "@/app/(auth)/pending/page";
import { address, bodies, button, fill, pass, reply, request } from "./auth-fixtures";

jest.mock("@/components/theme-provider", () => ({ useTheme: () => ({ theme: "dark" }) }));
const url = "/api/admin/admin/workspace-invitations";
const item = { id: "one", status: "pending", email: address, expires_at: "2030-02-01T12:00:00Z" };

async function openPanel(invite_only = true) {
  reply(url, { invite_only, invitations: [] });
  render(<MemberInvitationsPanel />);
  fireEvent.click(button(/Invite a member/));
  await screen.findByLabelText("Member email");
}

it("requires explicit revocation and refreshes membership invitation status", async () => {
  await openPanel();
  expect(screen.getByText("Invitation required.")).toBeVisible();
  fill("Member email", address);
  fill("Your current password", pass);
  reply(url, { delivery: "submitted" }, 201);
  reply(url, { invite_only: true, invitations: [item] });
  fireEvent.click(button("Send invitation"));
  fireEvent.click(await screen.findByRole("button", { name: /Revoke invitation for/ }));
  expect(screen.getByLabelText("Your current password")).toHaveValue("");
  const revoke = url + "/one/revoke";
  expect(bodies(revoke)).toEqual([]);
  reply(revoke, {});
  reply(url, { invite_only: true, invitations: [{ ...item, status: "revoked" }] });
  fill("Your current password", pass);
  fireEvent.click(button("Confirm revocation"));
  expect(await screen.findByText("revoked")).toBeVisible();
  expect(bodies(revoke)).toEqual([{ password: pass }]);
});

it("distinguishes open registration and delivery failure", async () => {
  await openPanel(false);
  expect(screen.getByText(/Open registration/)).toBeVisible();
  fill("Member email", address);
  fill("Your current password", pass);
  reply(url, { delivery: "failed" }, 201);
  reply(url, { invite_only: false, invitations: [item] });
  fireEvent.click(button("Send invitation"));
  expect(await screen.findByRole("status")).toHaveTextContent(/delivery failed.*Access history/);
  expect(screen.getByLabelText("Your current password")).toHaveValue("");
});

it("provides pending guidance without exposing a directory or fetching an account", () => {
  render(<PendingPage />);
  expect(screen.getByText("Waiting for workspace approval")).toBeVisible();
  expect(screen.getByText("Back to sign in")).toHaveAttribute("href", "/login");
  expect(request).not.toHaveBeenCalled();
});

it("dismisses a stale revoke form after a different reviewer updates the invitation", async () => {
  reply(url, { invite_only: true, invitations: [item] });
  render(<MemberInvitationsPanel />);
  fireEvent.click(button(/Invite a member/));
  fireEvent.click(await screen.findByRole("button", { name: /Revoke invitation for/ }));
  fill("Your current password", pass);
  reply(url, { invite_only: true, invitations: [{ ...item, status: "expired" }] });
  fireEvent.click(button("Refresh"));
  await screen.findByText("expired");
  expect(screen.queryByText("Confirm revocation")).not.toBeInTheDocument();
  expect(screen.getByLabelText("Your current password")).toHaveValue("");
  expect(bodies(url + "/one/revoke")).toEqual([]);
});
