import type { Metadata } from "next";
import { type ReactNode, Suspense } from "react";
import { AuthGate } from "@/components/AuthGate";
import { HealthBadge } from "@/components/HealthBadge";
import { NavFallback, NavLinks } from "@/components/Nav";
import "./globals.css";

export const metadata: Metadata = {
  title: "Voice Agent Console",
  description: "Multilingual AI voice agent: calls, leads and live test calls",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-full">
        <div className="flex min-h-screen">
          <aside className="sticky top-0 hidden h-screen w-60 shrink-0 flex-col justify-between border-r border-line bg-surface p-4 md:flex">
            <div>
              <div className="mb-6 px-3">
                <div className="text-sm font-semibold">Horizon Realty</div>
                <div className="text-xs text-muted">Voice agent console</div>
              </div>
              <Suspense fallback={<NavFallback />}>
                <NavLinks />
              </Suspense>
            </div>
            <HealthBadge />
          </aside>
          <div className="min-w-0 flex-1">
            <div className="border-b border-line bg-surface px-4 py-2 md:hidden">
              <Suspense fallback={<NavFallback />}>
                <details>
                  <summary className="cursor-pointer text-sm font-semibold">Menu</summary>
                  <div className="mt-2"><NavLinks /></div>
                </details>
              </Suspense>
            </div>
            <main className="mx-auto max-w-[1400px] p-4 md:p-8">
              <Suspense fallback={null}>
                <AuthGate>{children}</AuthGate>
              </Suspense>
            </main>
          </div>
        </div>
      </body>
    </html>
  );
}
