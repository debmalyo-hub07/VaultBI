import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { GoogleAccountControls } from "@/components/auth/GoogleAccountControls";
import { AdminSecurity } from "@/components/auth/AdminSecurity";
import { AccountProfile } from "@/components/auth/AccountProfile";
import { AcceptAdminInvitation } from "@/components/auth/AcceptAdminInvitation";
import { replacePortal } from "@/lib/auth-navigation";
import { address, auth, bodies, button, fill, google, pass, reply, request, router } from "./auth-fixtures";

jest.mock("next/navigation", () => ({ useRouter: () => router }));
jest.mock("@/components/theme-provider", () => ({ useTheme: () => ({ theme: "dark" }) }));
jest.mock("@/lib/auth-navigation");

const googleFirst = { enabled: true, linked: true, has_password: false, password_ready: false };
const profile = { username: "member", email: address, role: "finance_analyst", is_verified: true, display_name: "Demo" };
const details = auth + "admin-invitation/details";
const accept = auth + "admin-invitation/accept";
const token = "a".repeat(43);

it("requires the existing password to link and ignores unconfirmed success in the query string", async () => {
  history.replaceState(null, "", "/profile?google=linked");
  reply(google + "account", { ...googleFirst, has_password: true, linked: false });
  render(<GoogleAccountControls />);
  const link = await screen.findByRole("button", { name: "Link Google account" });
  expect(link).toBeDisabled();
  expect(screen.queryByRole("status")).toBeNull();
  fill("Current VaultBI password", pass);
  reply(google + "start", { detail: "Confirmation failed" }, 403);
  fireEvent.click(link);
  expect(await screen.findByRole("alert")).toHaveTextContent("Confirmation failed");
  expect(bodies(google + "start")).toEqual([{ intent: "link", current_password: pass }]);
  expect(link).toBeEnabled();
});

it("confirms successful linking from the account API", async () => {
  history.replaceState(null, "", "/profile?google=linked");
  reply(google + "account", { ...googleFirst, has_password: true });
  render(<GoogleAccountControls />);
  expect(await screen.findByRole("status")).toHaveTextContent("Google is linked");
  expect(screen.getByText(/Email and password are also available/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/New password/)).toBeNull();
});

it("requires fresh Google confirmation for Google-first accounts after cancellation", async () => {
  history.replaceState(null, "", "/profile?google=failed");
  reply(google + "account", googleFirst);
  render(<GoogleAccountControls />);
  const confirm = await screen.findByRole("button", { name: /Verify with Google/ });
  expect(screen.getByRole("alert")).toHaveTextContent("did not finish");
  expect(screen.queryByLabelText(/New password/)).toBeNull();
  reply(google + "start", { detail: "Try later" }, 503);
  fireEvent.click(confirm);
  expect(await screen.findByRole("alert")).toHaveTextContent("Try later");
  expect(bodies(google + "start")).toEqual([{ intent: "password" }]);
});

async function passwordForm() {
  reply(google + "account", { ...googleFirst, password_ready: true });
  render(<GoogleAccountControls />);
  await screen.findByLabelText(/New password/);
  fill(/New password/, pass);
  fill("Confirm password", pass);
}

it("requires matching passwords, then retires the initial password form", async () => {
  await passwordForm();
  fill("Confirm password", pass + "x");
  fireEvent.click(button("Set password"));
  expect(screen.getByRole("alert")).toHaveTextContent("must match");
  expect(bodies(google + "password")).toEqual([]);
  fill("Confirm password", pass);
  reply(google + "password", { status: "password_set" });
  fireEvent.click(button("Set password"));
  expect(await screen.findByRole("status")).toHaveTextContent("Password set");
  expect(screen.queryByLabelText(/New password/)).toBeNull();
  expect(bodies(google + "password")).toEqual([{ password: pass }]);
});

it.each([400, 403, 409])("requires renewed Google confirmation after HTTP %i", async status => {
  await passwordForm();
  reply(google + "password", { detail: "Verify again" }, status);
  fireEvent.click(button("Set password"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Verify again");
  expect(screen.queryByLabelText(/New password/)).toBeNull();
  expect(button(/Verify with Google/)).toBeEnabled();
});

it.each([true, false])("edits and discards the correct portal's profile (admin=%s)", async admin => {
  const url = admin ? "/api/admin/auth/admin/profile" : auth + "profile";
  const current = { ...profile, role: admin ? "admin" : profile.role };
  reply(url, current);
  if (admin) reply("/api/admin/auth/admin/security", { sessions: [], events: [] });
  else reply(google + "account", { enabled: false });
  render(<AccountProfile admin={admin} />);
  const input = await screen.findByLabelText("Display name");
  expect(screen.getByText("Verified")).toBeInTheDocument();
  expect(button("Save display name")).toBeDisabled();
  fill("Display name", "Temporary");
  fireEvent.click(button("Discard changes"));
  expect(input).toHaveValue("Demo");
  fill("Display name", "Pilot");
  reply(url, { ...current, display_name: "Pilot" });
  fireEvent.click(button("Save display name"));
  expect(await screen.findByText("Display name saved.")).toBeInTheDocument();
  expect(request).toHaveBeenCalledWith(url, expect.objectContaining({
    method: "PATCH", body: JSON.stringify({ display_name: "Pilot" }),
  }));
  expect(router.refresh).toHaveBeenCalledTimes(1);
  expect(button("Save display name")).toBeDisabled();
});

it("allows retry on profile load and preserves unsaved changes after a rejected update", async () => {
  const url = auth + "profile";
  reply(url, {}, 503);
  reply(url, profile);
  reply(google + "account", { enabled: false });
  render(<AccountProfile />);
  fireEvent.click(await screen.findByRole("button", { name: "Retry profile" }));
  await screen.findByLabelText("Display name");
  fill("Display name", "Draft");
  reply(url, { detail: "Save failed" }, 400);
  fireEvent.click(button("Save display name"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Save failed");
  expect(screen.getByLabelText("Display name")).toHaveValue("Draft");
  expect(router.refresh).not.toHaveBeenCalled();
});

function invitation() {
  history.replaceState(null, "", "/join#" + token);
  render(<AcceptAdminInvitation />);
  expect(location.hash).toBe("");
}

it.each(["", "#invalid"])("rejects a missing or malformed invitation locally (%s)", hash => {
  history.replaceState(null, "", "/join" + hash);
  render(<AcceptAdminInvitation />);
  expect(screen.getByRole("alert")).toHaveTextContent("Open the invitation");
  expect(screen.queryByText(/admin/i)).toBeNull();
  expect(request).not.toHaveBeenCalled();
  expect(location.hash).toBe("");
});

it("removes an expired token from the URL and keeps the form hidden", async () => {
  reply(details, { detail: "Invitation expired" }, 410);
  reply("/api/session", {}, 401);
  invitation();
  expect(await screen.findByRole("alert")).toHaveTextContent("Invitation expired");
  expect(screen.queryByRole("button", { name: "Accept invitation" })).toBeNull();
  expect(bodies(details)).toEqual([{ token }]);
});

it("defers invitation acceptance until session availability is known and supports retry", async () => {
  reply(details, { existing_account: false });
  reply("/api/session", {}, 502);
  invitation();
  expect(await screen.findByRole("alert")).toHaveTextContent("workspace session");
  expect(screen.queryByLabelText(/Choose a password/)).toBeNull();
  reply(details, { existing_account: false });
  reply("/api/session", {}, 401);
  fireEvent.click(button("Retry invitation check"));
  await screen.findByLabelText(/Choose a password/);
  fill(/Choose a username/, "newmember");
  fill(/Choose a password/, pass);
  reply(accept, { status: "accepted" });
  fireEvent.click(button("Accept invitation"));
  await waitFor(() => expect(replacePortal).toHaveBeenCalledWith("/admin/login"));
  expect(bodies(accept)).toEqual([{ token, password: pass, username: "newmember" }]);
});

it("requires successful workspace logout, then lets an invited existing account retry", async () => {
  reply(details, { existing_account: true });
  reply("/api/session", { authenticated: true });
  invitation();
  const logout = await screen.findByRole("button", { name: "Sign out of workspace" });
  reply(auth + "logout", { detail: "Logout failed" }, 500);
  fireEvent.click(logout);
  expect(await screen.findByRole("alert")).toHaveTextContent("Logout failed");
  expect(screen.queryByLabelText(/invited account/)).toBeNull();
  reply(auth + "logout", { status: "ok" });
  fireEvent.click(logout);
  const input = await screen.findByLabelText(/Password for the invited account/);
  expect(screen.queryByLabelText(/Choose a username/)).toBeNull();
  fill(/Password for the invited account/, pass);
  reply(accept, { detail: "Try again" }, 403);
  fireEvent.click(button("Accept invitation"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Try again");
  expect(input).toHaveValue("");
  expect(replacePortal).not.toHaveBeenCalled();
  fill(/Password for the invited account/, pass);
  reply(accept, { status: "accepted" });
  fireEvent.click(button("Accept invitation"));
  await waitFor(() => expect(replacePortal).toHaveBeenCalledWith("/admin/login"));
  expect(bodies(accept)).toEqual(Array(2).fill({ token, password: pass }));
});

it("keeps this session and asks for a password before revoking other sessions", async () => {
  const url = "/api/admin/auth/admin/security";
  const created = "2026-01-01T10:00:00Z";
  const current = { id: "here", device: "Chrome", created, current: true };
  reply(url, { sessions: [current, { id: "other", device: "Edge", created, current: false }], events: [] });
  render(<AdminSecurity />);
  expect(await screen.findByText(/This session/)).toBeInTheDocument();
  expect(screen.getAllByText("End session")).toHaveLength(1);
  fireEvent.click(screen.getByText("End session"));
  fill("Current password", pass);
  reply(url + "/revoke", { detail: "Denied" }, 403);
  fireEvent.click(button("Confirm sign-out"));
  expect(await screen.findByRole("status")).toHaveTextContent("Could not end");
  expect(screen.getByLabelText("Current password")).toHaveValue("");
  expect(bodies(url + "/revoke")[0]).toEqual({ password: pass, session_id: "other" });
  fireEvent.click(button("End all other sessions"));
  fill("Current password", pass);
  reply(url + "/revoke", { revoked: 1 });
  reply(url, { sessions: [current], events: [] });
  fireEvent.click(button("Confirm sign-out"));
  await waitFor(() => expect(screen.queryByText("End session")).toBeNull());
  expect(bodies(url + "/revoke")[1]).toEqual({ password: pass });
});
