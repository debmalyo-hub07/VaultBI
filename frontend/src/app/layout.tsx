import type { Metadata } from "next";
import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-sans/700.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/700.css";
import "./globals.css";
import { ThemeProvider } from "@/components/theme-provider";
import { RestorePageSession } from "@/components/auth/SessionActivity";

export const metadata: Metadata = {
  title: "VaultBI — Audited Fintech Payment & Ledger Intelligence",
  icons: { icon: { url: "/vaultbi-mark.png", type: "image/png", sizes: "128x128" } },
  description:
    "Natural language financial intelligence with deterministic minor-unit precision, multi-currency normalization, and cryptographic audit receipts.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen antialiased selection:bg-[var(--accent-primary)] selection:text-[var(--accent-primary-fg)]">
        <ThemeProvider><RestorePageSession />{children}</ThemeProvider>
      </body>
    </html>
  );
}
