import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ProductIntro } from "@/components/landing/ProductIntro";
import { SiteScene } from "@/components/landing/SiteScene";

const DOCUMENTS = {
  terms: {
    title: "Terms of use",
    description: "Draft terms for evaluating VaultBI with synthetic financial data.",
    sections: [
      { title: "Pilot access", body: "Use a pilot workspace you are authorized to access. Keep your sign-in credentials and verification codes private, and ask your workspace administrator to report suspected account misuse." },
      { title: "Synthetic data only", body: "Use generated examples. Keep real transaction records, payment card details, confidential information, and secrets out of prompts, imported datasets, and example libraries." },
      { title: "Permitted use", body: "Use Copilot, review controls, and CSV exports within the scope of your assigned role. Access other workspaces and share results only with the appropriate permission." },
      { title: "Review before relying on results", body: "The pilot is intended for workflow evaluation. Check the source, currency, reporting window, and exact values before reusing an analysis. Use a separate approved process for real financial, regulatory, or customer decisions." },
    ],
  },
  privacy: {
    title: "Privacy & cookies",
    description: "Draft notice describing the data handled by the current VaultBI pilot.",
    sections: [
      { title: "Accounts and verification", body: "VaultBI uses your username and email to establish an account. It stores a password hash, your role and workspace, and records that support verification and session management. A configured email delivery service may receive your address and verification message." },
      { title: "Queries and audit records", body: "The application stores screened conversation messages, saved analysis context, and audit records. Those records can include execution details and saved result snapshots. Resetting context clears the active analysis context. The conversation remains visible to its authorized owner." },
      { title: "Optional model processing", body: "Remote planning is disabled by default. For approved synthetic workspaces, the configured provider may receive screened question text, bounded conversation context, and a description of permitted data sources for query planning." },
      { title: "Session cookies and theme preference", body: "VaultBI uses separate HttpOnly session cookies for the user and admin portals. The theme choice is stored in your browser’s local storage." },
      { title: "Retention and inquiries", body: "The deployment operator should publish the applicable retention periods, service providers, and privacy contact before broader use. For a pilot account or data request, use the contact who arranged your workspace access." },
    ],
  },
  copyright: {
    title: "Copyright & notices",
    description: "Draft project ownership and third-party software notices.",
    sections: [
      { title: "VaultBI project materials", body: "The VaultBI name, icon, interface, and project materials identify this pilot. The copyright holder, publication year, and distribution terms are pending confirmation by the project owner." },
      { title: "Selected third-party components", body: "Packages and fonts retain their applicable licenses and notices. The table identifies selected UI dependencies from this build. The packages include their license materials for distribution review." },
    ],
  },
} as const;

type DocumentName = keyof typeof DOCUMENTS;
const LEGAL_LINKS = [
  { name: "terms", label: "Terms of use" },
  { name: "privacy", label: "Privacy & cookies" },
  { name: "copyright", label: "Copyright & notices" },
] as const;

const LICENSES = [
  ["Next.js, React, Motion, TanStack Table", "MIT"],
  ["Vega and Vega-Lite", "BSD 3-Clause"],
  ["Lucide React", "ISC"],
  ["IBM Plex Sans and JetBrains Mono", "SIL Open Font License 1.1"],
];

function getDocument(name: string) {
  if (!Object.hasOwn(DOCUMENTS, name)) notFound();
  return DOCUMENTS[name as DocumentName];
}

export async function generateMetadata({ params }: { params: Promise<{ document: string }> }): Promise<Metadata> {
  const doc = getDocument((await params).document);
  return { title: `${doc.title} | VaultBI`, description: doc.description, robots: { index: false, follow: true } };
}

export default async function LegalPage({ params }: { params: Promise<{ document: string }> }) {
  const { document } = await params;
  const doc = getDocument(document);
  const sections = doc.sections.map((section) => ({
    ...section, id: section.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, ""),
  }));
  return (
    <>
      <ProductIntro title={doc.title} description={doc.description} chapter="quiet" />
      <div className="site-policy-progress" data-policy-progress aria-hidden="true"><span /></div>
      <SiteScene chapter="quiet">
        <div className="site-wrap site-section site-legal-layout">
          <aside className="site-legal-rail">
            <nav aria-label="On this page" className="site-legal-nav" data-policy-toc>
              <p className="site-sample-label">On this page</p>
              {sections.map(({ id, title }) => <a key={id} href={`#${id}`}>{title}</a>)}
            </nav>
            <nav aria-label="Legal documents" className="site-legal-nav">
              <p className="site-sample-label">Legal</p>
              {LEGAL_LINKS.map(({ name, label }) => (
                <Link key={name} href={`/legal/${name}`} aria-current={document === name ? "page" : undefined}>{label}</Link>
              ))}
            </nav>
          </aside>
          <article className="site-legal-copy" data-policy-copy>
            {sections.map(({ id, title, body }) => <section key={id} id={id} tabIndex={-1}><h2>{title}</h2><p>{body}</p></section>)}
            {document === "copyright" && (
              <table className="site-license-table" aria-label="Selected dependency licenses">
                <thead><tr><th scope="col">Component</th><th scope="col">License</th></tr></thead>
                <tbody>{LICENSES.map(([component, license]) => <tr key={component}><th scope="row">{component}</th><td>{license}</td></tr>)}</tbody>
              </table>
            )}
          </article>
        </div>
      </SiteScene>
    </>
  );
}
