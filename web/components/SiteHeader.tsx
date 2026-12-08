"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ExternalIcon, HoldingPatternIcon } from "./icons";

const TABS = [
  { href: "/", label: "Atendimento" },
  { href: "/approvals", label: "Aprovações" },
] as const;

export function SiteHeader() {
  const pathname = usePathname().replace(/\/+$/, "") || "/";

  return (
    <header className="bg-tinta text-white">
      <div className="mx-auto flex h-16 max-w-[1120px] items-center gap-4 px-6 min-[640px]:gap-10">
        <Link href="/" className="flex items-center gap-2.5 no-underline">
          <HoldingPatternIcon />
          <b className="text-[19px] font-bold tracking-[-0.01em]">Layover</b>
          <span className="hidden text-[13px] opacity-70 min-[900px]:inline">Linhas Aéreas</span>
        </Link>
        <nav aria-label="Telas" className="flex h-full gap-4 min-[900px]:gap-7">
          {TABS.map((tab) => {
            const current = tab.href === pathname;
            return (
              <Link
                key={tab.href}
                href={tab.href}
                aria-current={current ? "page" : undefined}
                {...(current ? {} : { target: "_blank", rel: "noopener" })}
                className={`flex items-center gap-1.5 border-b-[3px] pt-[3px] text-[14px] font-medium whitespace-nowrap min-[640px]:text-[15px] no-underline hover:opacity-100 ${
                  current ? "border-espera opacity-100" : "border-transparent opacity-80"
                }`}
              >
                {tab.label}
                {!current && (
                  <>
                    <ExternalIcon />
                    <span className="sr-only">(abre em nova aba)</span>
                  </>
                )}
              </Link>
            );
          })}
        </nav>
      </div>
    </header>
  );
}
