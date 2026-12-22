import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useReducedMotion } from "motion/react";
import { usePathname } from "next/navigation";
import { SiteEffects } from "@/components/landing/SiteEffects";
import { LandingNavbar } from "@/components/landing/LandingNavbar";
import { SiteFooter } from "@/components/landing/SiteFooter";
import Home from "@/app/(site)/page";
import Workflow from "@/app/(site)/workflow/page";
import About from "@/app/(site)/about/page";
import Features from "@/app/(site)/features/page";
import Security from "@/app/(site)/security/page";
import Demo from "@/app/(site)/demo/page";
import Legal, { generateMetadata } from "@/app/(site)/legal/[document]/page";
import { button } from "./auth-fixtures";

jest.mock("next/navigation", () => ({ usePathname: jest.fn(), notFound: () => { throw new Error("Missing document"); } }));
jest.mock("motion/react", () => ({ ...jest.requireActual("motion/react"), useReducedMotion: jest.fn() }));
jest.mock("@/components/landing/HeroArtwork", () => ({ HeroArtwork: () => null }));

beforeEach(() => {
  (usePathname as jest.Mock).mockReturnValue("/features");
  (useReducedMotion as jest.Mock).mockReturnValue(false);
});
afterEach(() => {
  jest.restoreAllMocks();
  localStorage.clear();
});

function checkNavigation() {
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  for (const link of screen.getAllByRole("link")) {
    expect(link).toHaveAccessibleName();
    const href = link.getAttribute("href")!;
    if (href.startsWith("#")) expect(document.getElementById(href.slice(1))).toBeInTheDocument();
  }
  for (const control of screen.queryAllByRole("button")) expect(control).toHaveAccessibleName();
}

test.each([Home, Workflow, About, Features, Security, Demo])("%p has a single main heading and named controls with valid anchors", Page => {
  render(<Page />);
  checkNavigation();
});

test("sample analysis updates table and selection together", () => {
  render(<Demo />);
  const rows = () => within(screen.getByRole("table", { name: "Result table" })).getAllByRole("row");
  expect(rows()).toHaveLength(5);
  fireEvent.click(button("Latest week"));
  expect(button("Latest week")).toHaveAttribute("aria-pressed", "true");
  expect(button("Weekly trend")).toHaveAttribute("aria-pressed", "false");
  expect(rows()).toHaveLength(2);
  expect(rows()[1]).toHaveTextContent("$134,210.50");
});

test.each(["privacy", "copyright", "terms"])("%s has working section links, document navigation and reading progress", async documentName => {
  const path = "/legal/" + documentName;
  (usePathname as jest.Mock).mockReturnValue(path);
  const props = { params: Promise.resolve({ document: documentName }) };
  const metadata = await generateMetadata(props);
  render(<SiteEffects>{await Legal(props)}</SiteEffects>);
  checkNavigation();
  expect(metadata.title).toContain(screen.getByRole("heading", { level: 1 }).textContent);
  const nav = screen.getByRole("navigation", { name: "Legal documents" });
  expect(within(nav).getByRole("link", { current: "page" })).toHaveAttribute("href", path);
  const toc = screen.getByRole("navigation", { name: "On this page" });
  await waitFor(() => expect(within(toc).getByRole("link", { current: "location" })).toBeInTheDocument());
  expect(document.querySelector<HTMLElement>("[data-policy-progress]")!.style.getPropertyValue("--policy-progress")).toBe("1.000");
});

test("unknown document returns a missing page", async () => {
  await expect(Legal({ params: Promise.resolve({ document: "unknown" }) })).rejects.toThrow("Missing document");
});

test("public mobile navigation closes with Escape and restores focus", () => {
  render(<><LandingNavbar /><SiteFooter /></>);
  const summary = screen.getByText("Site menu").closest("summary")!;
  fireEvent.click(summary);
  const nav = screen.getByRole("navigation", { name: "Mobile navigation" });
  const link = within(nav).getByRole("link", { current: "page" });
  expect(link).toHaveAttribute("href", "/features");
  link.focus();
  fireEvent.keyDown(link, { key: "Escape" });
  expect(summary).toHaveFocus();
  expect(summary.closest("details")).not.toHaveAttribute("open");
  fireEvent.click(summary);
  fireEvent.click(screen.getByRole("contentinfo"));
  expect(summary.closest("details")).not.toHaveAttribute("open");
  expect(document.querySelector('a[href^="/admin"]')).toBeNull();
});

test("signed-in links lead to the workspace", () => {
  render(<><LandingNavbar workspaceLabel="Open Finance" /><SiteFooter workspaceLabel="Open Finance" /></>);
  const footer = screen.getByRole("navigation", { name: "Footer access" });
  expect(within(footer).getByRole("link", { name: "Open Finance" })).toHaveAttribute("href", "/workspace");
  expect(document.querySelector('a[href="/login"]')).toBeNull();
});

test("reduced motion takes precedence over stored effects", () => {
  localStorage.setItem("vaultbi-site-effects", "active");
  (useReducedMotion as jest.Mock).mockReturnValue(true);
  render(<SiteEffects><LandingNavbar /></SiteEffects>);
  expect(button("Effects paused by system preference")).toBeDisabled();
  expect(document.querySelector(".vault-site")).toHaveAttribute("data-site-effects", "paused");
});

test("pause persists and the current chapter follows scroll", async () => {
  render(<SiteEffects><LandingNavbar /><Features /></SiteEffects>);
  const link = within(screen.getByRole("navigation", { name: "On this page" })).getAllByRole("link")[0];
  const section = document.querySelector<HTMLElement>(link.getAttribute("href")!)!;
  const bounds = jest.spyOn(section, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 600, window.innerHeight));
  fireEvent.scroll(window);
  await waitFor(() => expect(link).toHaveAttribute("aria-current", "location"));
  bounds.mockReturnValue(new DOMRect(0, -900, 600, 300));
  fireEvent.scroll(window);
  await waitFor(() => expect(link).not.toHaveAttribute("aria-current"));
  fireEvent.click(button("Pause effects"));
  expect(localStorage.getItem("vaultbi-site-effects")).toBe("paused");
  fireEvent.click(button("Resume effects"));
  expect(localStorage.getItem("vaultbi-site-effects")).toBe("active");
});
