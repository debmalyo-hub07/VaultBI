import { fireEvent, render, screen, within } from "@testing-library/react";
import { HeroSection } from "@/components/landing/HeroSection";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { SiteEffects } from "@/components/landing/SiteEffects";
import { SiteFooter } from "@/components/landing/SiteFooter";
import DemoPage from "@/app/(site)/demo/page";
import { sessionNavigationParams } from "@/lib/session-navigation";

jest.mock("next/navigation", () => ({ usePathname: () => "/features" }));

describe("VaultBI public site", () => {
  it("keeps the signed-out demo chart, table and receipt on the same fixture", () => {
    render(<DemoPage />);
    expect(screen.getByRole("heading", { name: "Finance demo" })).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Result table" })).getAllByRole("row")).toHaveLength(5);
    fireEvent.click(screen.getByRole("button", { name: "Latest week" }));
    const table = screen.getByRole("table", { name: "Result table" });
    expect(within(table).getAllByRole("row")).toHaveLength(2);
    expect(within(table).getByRole("cell", { name: "$134,210.50" })).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: /weekly settled volume/i })).getByText("$134,210.50")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Inspect sample receipt"));
    expect(screen.getByText("1 row · Settlement sample v1")).toBeVisible();
    expect(sessionNavigationParams("/admin", "/demo").get("from")).toBe("/demo");
  });

  it("updates the synthetic total and receipt when the sample changes", () => {
    render(<HeroSection />);
    expect(screen.getByText("$486,771.25")).toBeInTheDocument();
    const latest = screen.getByRole("button", { name: "Latest week" });
    fireEvent.click(latest);
    expect(latest).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText("$486,771.25")).not.toBeInTheDocument();
    const receipt = screen.getByText("Inspect sample receipt");
    fireEvent.click(receipt);
    expect(receipt.closest("details")).toHaveAttribute("open");
    expect(screen.getByText("Nov 23–29, 2026 · USD")).toBeInTheDocument();
  });

  it("marks the current product page and returns focus when the mobile menu closes", () => {
    render(<LandingNavbar />);
    const desktop = screen.getByRole("navigation", { name: "Product" });
    expect(within(desktop).getByRole("link", { name: "Features" })).toHaveAttribute("aria-current", "page");
    expect(within(desktop).getByRole("link", { name: "About" })).toHaveAttribute("href", "/about");
    const toggle = screen.getByText("Site menu").closest("summary")!;
    fireEvent.click(toggle);
    const mobile = screen.getByRole("navigation", { name: "Mobile navigation" });
    const workflows = within(mobile).getByRole("link", { name: "Workflow" });
    expect(workflows).toHaveAttribute("href", "/workflow");
    workflows.focus();
    fireEvent.keyDown(workflows, { key: "Escape" });
    expect(toggle.closest("details")).not.toHaveAttribute("open");
    expect(toggle).toHaveFocus();
  });

  it("shows the active workspace in the header, mobile menu, and footer", () => {
    render(<><LandingNavbar workspaceLabel="Executive workspace" /><SiteFooter workspaceLabel="Executive workspace" /></>);
    const header = screen.getByRole("banner");
    const desktop = header.querySelector<HTMLElement>(".site-nav-actions")!;
    expect(within(desktop).getByRole("link", { name: "Executive workspace" })).toHaveAttribute("href", "/workspace");
    fireEvent.click(within(header).getByText("Site menu"));
    const mobile = screen.getByRole("navigation", { name: "Mobile navigation" });
    expect(within(mobile).getByRole("link", { name: "Executive workspace" })).toHaveAttribute("href", "/workspace");
    const access = screen.getByRole("navigation", { name: "Footer access" });
    expect(within(access).getByRole("link", { name: "Executive workspace" })).toHaveAttribute("href", "/workspace");
    expect(screen.queryByRole("link", { name: /admin portal|sign in|create an account/i })).not.toBeInTheDocument();
  });

  it("keeps signed-out workspace access and the demo in the public navigation", () => {
    const { container } = render(<><LandingNavbar /><SiteFooter /></>);
    const header = screen.getByRole("banner");
    const desktop = header.querySelector<HTMLElement>(".site-nav-actions")!;
    expect(within(desktop).getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
    fireEvent.click(within(header).getByText("Site menu"));
    const mobile = screen.getByRole("navigation", { name: "Mobile navigation" });
    expect(within(mobile).getByRole("link", { name: "Finance demo" })).toHaveAttribute("href", "/demo");
    expect(within(screen.getByRole("navigation", { name: "Footer access" })).getByRole("link", { name: "Sign in" }))
      .toHaveAttribute("href", "/login");
    expect(container.querySelector('a[href^="/admin"]')).toBeNull();
  });

  it("persists paused effects when the public site mounts again", async () => {
    const key = "vaultbi-site-effects";
    window.localStorage.removeItem(key);
    const first = render(<SiteEffects><LandingNavbar /></SiteEffects>);
    fireEvent.click(await screen.findByRole("button", { name: "Pause effects" }));
    expect(first.container.firstElementChild).toHaveAttribute("data-site-effects", "paused");
    first.unmount();

    const restored = render(<SiteEffects><LandingNavbar /></SiteEffects>);
    expect(await screen.findByRole("button", { name: "Resume effects" })).toBeInTheDocument();
    expect(restored.container.firstElementChild).toHaveAttribute("data-site-effects", "paused");
    window.localStorage.removeItem(key);
  });

  it("accepts About as a first-party session recovery fallback", () => {
    expect(sessionNavigationParams("/admin", "/about").get("from")).toBe("/about");
    expect(sessionNavigationParams("/admin", "//about").has("from")).toBe(false);
  });
});
