import { headers } from "next/headers";
import { resolvePortalSession, redirectActivePortal } from "@/lib/server-session";
import Workspace from "@/app/workspace/page";
import Profile from "@/app/profile/page";
import Reconnect from "@/app/session/reconnect/page";
import Console from "@/app/admin/(console)/layout";
import Copilot from "@/app/admin/(console)/copilot/page";
import Users from "@/app/admin/(console)/users/page";
import Governance from "@/app/admin/(console)/governance/page";
import Invitations from "@/app/admin/(console)/invitations/page";
import Site from "@/app/(site)/layout";

jest.mock("next/headers", () => ({ headers: jest.fn() }));
jest.mock("next/navigation", () => ({ redirect: (path: string) => { throw new Error(path); } }));
jest.mock("@/lib/server-session", () => ({ resolvePortalSession: jest.fn(), redirectActivePortal: jest.fn() }));
jest.mock("@/components/layout/finance-workspace.css", () => ({}));
jest.mock("@/components/auth/account-link.css", () => ({}));
jest.mock("@/components/auth/profile.css", () => ({}));
jest.mock("@/app/(site)/site.css", () => ({}));

const resolve = resolvePortalSession as jest.Mock;
const signedIn = { status: "authenticated", user: { user_id: "u", username: "Sample", role: "finance_analyst",
  email: "member@example.test" }, capabilities: { canReviewApprovals: false, canExportCsv: true } };
const expired = { status: "unauthenticated", refresh_available: true };
function pageHeader(path: string) {
  (headers as jest.Mock).mockResolvedValue(new Headers({ "x-vaultbi-page": path }));
}

beforeEach(() => jest.clearAllMocks());

test.each([["workspace", Workspace], ["profile", Profile]] as const)("%s respects user session states", async (name, page) => {
  resolve.mockResolvedValueOnce(expired).mockResolvedValueOnce({ status: "unauthenticated" })
    .mockResolvedValueOnce({ status: "backend_unavailable" }).mockResolvedValueOnce(signedIn);
  await expect(page()).rejects.toThrow("/api/session/restore?page=/" + name);
  await expect(page()).rejects.toThrow("/login");
  expect((await page()).props.portalLabel).toBe(name === "workspace" ? "User Workspace" : "Profile");
  const rendered = await page();
  expect(redirectActivePortal).toHaveBeenCalledWith("admin");
  expect(resolve).toHaveBeenCalledWith("user");
  if (name === "workspace") expect(rendered.props).toMatchObject({ apiBase: "/api/proxy", capabilities: signedIn.capabilities });
  else expect(rendered.props).not.toHaveProperty("portalLabel");
});

test.each([
  ["users", Users, { adminUserId: "u" }],
  ["invitations", Invitations, { adminUserId: "u" }],
  ["governance", Governance, { defaultEmail: signedIn.user.email }],
  ["copilot", Copilot, { embedded: true, apiBase: "/api/admin" }],
] as const)("admin %s requires its own session", async (path, page, expected) => {
  resolve.mockResolvedValueOnce(expired).mockResolvedValueOnce({ status: "unauthenticated" })
    .mockResolvedValueOnce({ ...signedIn, user: { ...signedIn.user, role: "admin" } });
  await expect(page()).rejects.toThrow("/api/session/restore?page=/admin/" + path);
  await expect(page()).rejects.toThrow("/admin/login");
  expect((await page()).props).toMatchObject(expected);
  expect(resolve).toHaveBeenCalledWith("admin");
});

test("console distinguishes setup, login, outage and active administrator", async () => {
  const layout = () => Console({ children: "Restricted" });
  resolve.mockResolvedValueOnce({ status: "unauthenticated", admin_exists: false })
    .mockResolvedValueOnce({ status: "unauthenticated", admin_exists: true })
    .mockResolvedValueOnce({ status: "backend_unavailable" }).mockResolvedValueOnce(signedIn);
  await expect(layout()).rejects.toThrow("/admin/setup");
  await expect(layout()).rejects.toThrow("/admin/login");
  expect((await layout()).props).toMatchObject({ portal: "admin", portalLabel: "Admin Console" });
  expect((await layout()).props.children).toBe("Restricted");
});

test.each([["/admin/users", "/admin/users"], ["/profile", "/admin"]])("console restore from %s stays in admin", async (path, target) => {
  pageHeader(path);
  resolve.mockResolvedValueOnce(expired);
  await expect(Console({ children: null })).rejects.toThrow("/api/session/restore?page=" + encodeURIComponent(target));
});

test("public site session refresh keeps the current page and a focusable skip target", async () => {
  resolve.mockResolvedValueOnce(expired).mockResolvedValueOnce(signedIn);
  pageHeader("/features");
  await expect(Site({ children: null })).rejects.toThrow("/api/session/restore?page=%2Ffeatures&from=%2Ffeatures");
  const site = await Site({ children: "Content" });
  const [skip, nav, main] = site.props.children;
  expect(skip.props.href).toBe("#" + main.props.id);
  expect(main.props.tabIndex).toBe(-1);
  expect(nav.props.workspaceLabel).toBeTruthy();
});

test("reconnect validates destinations and ignores unknown fallback pages", async () => {
  const reconnect = (page: string) => Reconnect({ searchParams: Promise.resolve({ page, from: "/unknown" }) });
  await expect(reconnect("/missing")).rejects.toThrow("/login");
  const result = await reconnect("/admin/users");
  expect(result.props).toMatchObject({ portal: "admin", recoveryHref: "/api/session/restore?page=%2Fadmin%2Fusers" });
});
