"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ExternalIcon, HoldingPatternIcon } from "./icons";

export const REPO_URL ="https://github.com/cauedev30/layover";

const TABS = [
  { href: "/", label: "Atendimento" },
  { href: "/approvals", label: "Aprovações" },
] as const;

export function SiteHeader() {
  const pathname = usePathname().replace(/\/+$/, "") || "/";

  return (
    <header className="bg-tinta text-white">
      <div className="mx-auto flex h-16 max-w-[1120px] items-center gap-[14px] px-4 max-[380px]:gap-2.5 min-[900px]:gap-10 min-[900px]:px-6">
        <Link href="/" className="flex items-center gap-[7px] no-underline min-[900px]:gap-2.5">
          <HoldingPatternIcon />
          <b className="text-[17px] font-bold tracking-[-0.01em] min-[900px]:text-[19px]">
            Layover
          </b>
        </Link>
        <nav aria-label="Telas" className="flex h-full gap-3 max-[380px]:gap-2 min-[900px]:gap-7">
          {TABS.map((tab) => {
            const current = tab.href === pathname;
            return (
              <Link
                key={tab.href}
                href={tab.href}
                aria-current={current ? "page" : undefined}
                {...(current ? {} : { target: "_blank", rel: "noopener" })}
                className={`flex items-center gap-1.5 border-b-[3px] pt-[3px] text-[13.5px] font-medium whitespace-nowrap max-[380px]:text-[13px] min-[900px]:text-[15px] no-underline hover:opacity-100 ${
                  current ? "border-espera opacity-100" : "border-transparent opacity-80"
                }`}
              >
                {tab.label}
                {!current && (
                  <>
                    {/* No room for it next to the code link on a phone; the words below stay for screen readers. */}
                    <span className="hidden min-[640px]:inline">
                      <ExternalIcon />
                    </span>
                    <span className="sr-only">(abre em nova aba)</span>
                  </>
                )}
              </Link>
            );
          })}
        </nav>
        {/* The visible text is short on a phone; the name is the same on both screens. */}
        <a
          href={REPO_URL}
          target="_blank"
          rel="noopener"
          aria-label="Código no GitHub (abre em nova aba)"
          className="ml-auto text-[13.5px] font-semibold whitespace-nowrap no-underline hover:underline max-[380px]:text-[13px] min-[900px]:text-[15px]"
        >
          <span data-label="wide" className="hidden min-[900px]:inline">
            Código no GitHub
          </span>
          <span data-label="narrow" className="min-[900px]:hidden">
            GitHub
          </span>
        </a>
      </div>
    </header>
  );
}
