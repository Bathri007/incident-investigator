import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

// Inter is the fallback where the system UI font is not a clean sans (e.g. Windows).
const inter = Inter({ subsets: ["latin"], weight: ["400", "500", "600", "700"], variable: "--font-inter" });

export const metadata: Metadata = {
  title: "Incident Investigator",
  description: "An AI on-call agent that investigates production alerts with cited evidence.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={inter.variable}>
      <body>
        <header className="topbar">
          <div className="topbar-inner">
            <a href="/" className="brand">
              <span className="brand-mark" aria-hidden />
              Incident Investigator
            </a>
            <nav className="topnav">
              <a href="/#start">Investigate</a>
              <a href="/#recent">Recent</a>
            </nav>
          </div>
        </header>
        <div className="ribbon">
          AI on-call agent. Every root cause is backed by cited evidence, and every fix needs your approval.
        </div>
        <main className="page">{children}</main>
        <footer className="footer">
          <div className="footer-inner">
            <span>Incident Investigator · B.Tech final-year project</span>
            <span>Replay demo: approved fixes are simulated.</span>
          </div>
        </footer>
      </body>
    </html>
  );
}
