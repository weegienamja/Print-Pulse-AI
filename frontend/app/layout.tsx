import type { Metadata } from "next";
import "@fontsource/public-sans/latin-400.css";
import "@fontsource/public-sans/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "./style.css";
import "./workbench.css";

export const metadata: Metadata = {title: "PrintPulse AI · Printer observability",
  description: "Local printer telemetry and connection diagnostics"};
export default function RootLayout({ children }: {children: React.ReactNode}) {
  return <html lang="en-GB"><body>{children}</body></html>;
}
