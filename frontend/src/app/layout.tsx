import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "Dependency Time Machine",
  description: "Predictive Software Reliability & Upgrade Intelligence",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-[#090d16] text-slate-100 antialiased">
        <header className="border-b border-slate-800 bg-slate-950/80 backdrop-blur">
          <div className="mx-auto flex max-w-7xl items-center justify-between px-6 py-4">
            <Link href="/" className="flex items-center gap-2 font-semibold text-sky-400">
              <span>Dependency Time Machine</span>
              <span className="rounded bg-sky-500/15 px-2 py-0.5 text-xs text-sky-300">
                Python MVP
              </span>
            </Link>
            <nav className="flex items-center gap-6 text-sm text-slate-300">
              <Link href="/" className="hover:text-white">
                Repositories
              </Link>
            </nav>
          </div>
        </header>
        <main className="mx-auto max-w-7xl px-6 py-8">{children}</main>
      </body>
    </html>
  );
}
