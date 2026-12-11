import Link from "next/link";
import { VaultBrand } from "@/components/VaultBrand";
import { SiteScene } from "./SiteScene";

const GROUPS = [
  { title: "Product", links: [["About", "/about"], ["Features", "/features"], ["Workflow", "/workflow"], ["Security", "/security"], ["Finance demo", "/demo"]] },
  { title: "Access", links: [["Sign in", "/login"], ["Admin portal", "/admin/login"], ["Create an account", "/signup"]] },
  { title: "Legal", links: [["Terms of use", "/legal/terms"], ["Privacy & cookies", "/legal/privacy"], ["Copyright & notices", "/legal/copyright"]] },
] as const;

export function SiteFooter({ workspaceLabel }: { workspaceLabel?: string }) {
  return (
    <SiteScene as="footer" chapter="quiet" className="site-footer">
      <div className="site-wrap">
        <div className="site-footer-main site-reveal">
          <div className="site-footer-brand">
            <Link href="/" aria-label="VaultBI home"><VaultBrand size={36} /></Link>
            <p>Financial intelligence with auditable results.</p>
          </div>
          {GROUPS.map(({ title, links }) => (
            <nav key={title} aria-label={`Footer ${title.toLowerCase()}`}>
              <h2>{title}</h2>
              <ul>{(title === "Access" && workspaceLabel ? [[workspaceLabel, "/workspace"]] : links)
                .map(([label, href]) => <li key={href}><Link href={href}>{label}</Link></li>)}</ul>
            </nav>
          ))}
        </div>
        <div className="site-footer-bottom">
          <span>VaultBI · Synthetic-data pilot</span>
          <Link href="/legal/copyright">Copyright &amp; third-party notices</Link>
        </div>
      </div>
    </SiteScene>
  );
}
