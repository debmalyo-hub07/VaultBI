const adminPages = new Set([
  "/admin", "/admin/copilot", "/admin/governance", "/admin/model-studio", "/admin/users", "/admin/invitations", "/admin/profile",
]);
const userPages = new Set(["/workspace", "/profile"]);
const fallbackPages = new Set([
  "/", "/about", "/features", "/workflow", "/security", "/demo", "/legal/terms", "/legal/privacy", "/legal/copyright",
  "/login", "/signup", "/verify-otp", "/workspace", "/profile", "/admin/login", "/admin/setup", "/admin/accept-invitation",
]);

export function sessionPortal(page: string) {
  if (adminPages.has(page)) return "admin";
  if (userPages.has(page)) return "user";
  return null;
}

export function sessionNavigationParams(page: string, from: string | null) {
  const params = new URLSearchParams({ page });
  if (from && fallbackPages.has(from)) params.set("from", from);
  return params;
}
