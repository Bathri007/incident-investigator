import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Incident Investigator",
  description: "An AI on-call agent that investigates production alerts with cited evidence.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <header className="topbar">
          <a href="/" className="brand">
            <span className="brand-dot" aria-hidden />
            Incident Investigator
          </a>
          <span className="topbar-note">AI on-call agent - every fix needs a human approval</span>
        </header>
        <main className="page">{children}</main>
      </body>
    </html>
  );
}
