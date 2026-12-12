"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { isPublicPath, logout, useMe } from "@/lib/auth";

const LINKS = [
  { href: "/", label: "Overview", icon: "◧" },
  { href: "/test-call", label: "Test call", icon: "◉" },
  { href: "/calls", label: "Calls", icon: "☏" },
  { href: "/leads", label: "Leads", icon: "◆" },
  { href: "/customers", label: "Customers", icon: "◍" },
  { href: "/rules", label: "Qualification rules", icon: "≡" },
];

export function NavLinks() {
  const path = usePathname();
  const { data } = useMe();
  const locked = data?.login_required === true && !data.admin;
  const links = locked ? LINKS.filter((l) => isPublicPath(l.href)) : LINKS;
  return (
    <nav className="flex flex-col gap-0.5">
      {links.map((l) => {
        const active = l.href === "/" ? path === "/" : path.startsWith(l.href);
        return (
          <Link
            key={l.href}
            href={l.href}
            aria-current={active ? "page" : undefined}
            className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm ${
              active ? "bg-accent-soft font-medium text-accent" : "text-muted hover:bg-surface-2 hover:text-ink"
            }`}
          >
            <span aria-hidden className="w-4 text-center">{l.icon}</span>
            {l.label}
          </Link>
        );
      })}
      {data?.login_required && (
        locked ? (
          <Link href="/" className="mt-3 px-3 py-2 text-xs text-muted hover:text-ink">Admin sign-in</Link>
        ) : (
          <button type="button" onClick={() => void logout()} className="mt-3 px-3 py-2 text-left text-xs text-muted hover:text-ink">
            Sign out
          </button>
        )
      )}
    </nav>
  );
}

export function NavFallback() {
  return (
    <nav className="flex flex-col gap-0.5">
      {LINKS.map((l) => (
        <Link key={l.href} href={l.href} className="flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-muted">
          <span aria-hidden className="w-4 text-center">{l.icon}</span>
          {l.label}
        </Link>
      ))}
    </nav>
  );
}
