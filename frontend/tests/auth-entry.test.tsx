import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import Login from "@/app/(auth)/login/page";
import Signup from "@/app/(auth)/signup/page";
import Admin from "@/app/admin/login/page";
import { openConsent, replacePortal } from "@/lib/auth-navigation";
import { address, auth, bodies, button, fill, google, pass, queue, reply, router } from "./auth-fixtures";

jest.mock("next/navigation", () => ({ useRouter: () => router }));
jest.mock("@/components/theme-provider", () => ({ useTheme: () => ({ theme: "dark" }) }));
jest.mock("@/lib/auth-navigation");

function publicEntry(enabled = false, authenticated = false) {
  reply("/api/session", { authenticated });
  reply(google + "status", { enabled });
}

function signup() {
  publicEntry();
  render(<Signup />);
  fill("Username", "  member  ");
  fill("Work Email", address);
  fill(/^Password /, pass);
}

it("submits trimmed signup data and sends only a reference and delivery mode to verification", async () => {
  signup();
  reply(auth + "signup", { verification_ref: "synthetic/ref+", otp_delivery: "brevo" });
  fireEvent.click(button("Continue"));
  await waitFor(() => expect(router.push).toHaveBeenCalledWith("/verify-otp?ref=synthetic%2Fref%2B&delivery=brevo"));
  expect(bodies(auth + "signup")).toEqual([{ username: "member", email: address, password: pass }]);
});

it("keeps duplicate signup on the form and allows retry", async () => {
  signup();
  reply(auth + "signup", { detail: "Already registered" }, 409);
  fireEvent.click(button("Continue"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Already registered");
  expect(button("Continue")).toBeEnabled();
  expect(router.push).not.toHaveBeenCalled();
});

it("validates signup fields and toggles masking without submitting", () => {
  publicEntry();
  render(<Signup />);
  const password = screen.getByLabelText(/^Password /);
  expect(password).toHaveAttribute("minlength", "10");
  expect(password).toHaveAttribute("type", "password");
  fireEvent.click(button("Show password"));
  expect(password).toHaveAttribute("type", "text");
  fireEvent.click(button("Hide password"));
  expect(password).toHaveAttribute("type", "password");
  fill("Work Email", "invalid");
  fireEvent.click(button("Continue"));
  expect(screen.getByLabelText("Work Email")).toBeInvalid();
  expect(bodies(auth + "signup")).toEqual([]);
});

it.each([Login, Signup])("returns a signed-in user to the workspace from %p", async (Page) => {
  publicEntry(false, true);
  render(<Page />);
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/workspace"));
});

it.each([
  { admin: false, path: auth + "login", target: "/workspace", name: "Sign In" },
  { admin: true, path: "/api/admin/auth/admin/login", target: "/admin", name: "Continue with password" },
])("keeps $target credentials and redirects portal-specific on rejection and retry", async ({admin, path, target, name}) => {
  if (admin) reply("/api/admin/session", { authenticated: false, admin_exists: true });
  else publicEntry();
  render(admin ? <Admin /> : <Login />);
  await screen.findByRole("button", { name });
  fill(/Username or Email/, "  member ");
  fill("Password", pass);
  reply(path, { detail: "Credentials rejected" }, 401);
  fireEvent.click(button(name));
  expect(await screen.findByRole("alert")).toHaveTextContent("Credentials rejected");
  expect(replacePortal).not.toHaveBeenCalled();
  reply(path, admin ? { status: "verification_required", challenge_id: "synthetic", minutes: 5 } : { status: "ok" });
  fireEvent.click(button(name));
  if (admin) {
    await screen.findByLabelText("Sign-in code");
    expect(screen.queryByLabelText("Password")).toBeNull();
    expect(replacePortal).not.toHaveBeenCalled();
    fill("Sign-in code", "123456");
    const verify = "/api/admin/auth/admin/verify-login";
    reply(verify, { detail: "Code expired" }, 401);
    fireEvent.click(button("Verify and sign in"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Code expired");
    expect(replacePortal).not.toHaveBeenCalled();
    reply(verify, { status: "authenticated" });
    fireEvent.click(button("Verify and sign in"));
    expect(bodies(verify)[0]).toEqual({ challenge_id: "synthetic", code: "123456" });
  }
  await waitFor(() => expect(replacePortal).toHaveBeenCalledWith(target));
  expect(bodies(path)).toEqual(Array(2).fill({ identifier: "member", password: pass }));
});

it("redirects an existing administrator to the console", async () => {
  reply("/api/admin/session", { authenticated: true });
  render(<Admin />);
  await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/admin"));
  expect(screen.queryByLabelText("Password")).toBeNull();
});

it("offers setup only when the admin status explicitly reports no administrator", async () => {
  reply("/api/admin/session", { authenticated: false, admin_exists: false });
  render(<Admin />);
  expect(await screen.findByRole("link", { name: /setup instructions/ })).toHaveAttribute("href", "/admin/setup");
  expect(screen.queryByLabelText("Password")).toBeNull();
});

it("shows reconnect instead of setup on admin session outage", async () => {
  reply("/api/admin/session", {}, 502);
  render(<Admin />);
  expect(await screen.findByRole("status")).toHaveTextContent(/retry automatically/i);
  expect(screen.queryByText(/setup instructions/)).toBeNull();
});

it.each(["login", "signup"])("starts %s consent with the right intent", async (intent) => {
  publicEntry(true);
  const url = "https://accounts.google.com/o/oauth2/v2/auth?state=example";
  reply(google + "start", { url });
  render(intent === "login" ? <Login /> : <Signup />);
  fireEvent.click(await screen.findByRole("button", { name: /with Google/ }));
  await waitFor(() => expect(openConsent).toHaveBeenCalledWith(new URL(url)));
  expect(bodies(google + "start")).toEqual([{ intent }]);
});

it("rejects a misconfigured consent destination and restores the sign-in button", async () => {
  publicEntry(true);
  reply(google + "start", { url: "https://example.test/" });
  render(<Login />);
  fireEvent.click(await screen.findByRole("button", { name: /with Google/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent(/unavailable/);
  expect(openConsent).not.toHaveBeenCalled();
  expect(button(/with Google/)).toBeEnabled();
});

it("explains pending Google access without opening the workspace", async () => {
  history.replaceState(null, "", "/login?google=pending");
  reply("/api/session", {}, 401);
  reply(google + "status", { enabled: true });
  render(<Login />);
  expect(await screen.findByRole("status")).toHaveTextContent("Workspace approval is pending");
  expect(router.replace).not.toHaveBeenCalled();
});

it("keeps password sign-in available after cancelled Google consent and a provider outage", async () => {
  history.replaceState(null, "", "/login?google=failed");
  reply("/api/session", {}, 401);
  queue(google + "status", async () => { throw new Error("offline"); });
  render(<Login />);
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be completed");
  expect(button("Sign In")).toBeEnabled();
  expect(screen.queryByRole("button", { name: /with Google/ })).toBeNull();
});
