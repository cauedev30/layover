"use client";

import { useEffect, useState } from "react";
import { describeError, listScenarios } from "@/lib/api";
import { useWaking } from "@/lib/useWaking";
import type { Scenario } from "@/lib/api";
import { Route } from "./Route";
import { REPO_URL } from "./SiteHeader";
import { WakingNotice } from "./WakingNotice";

export function ScenarioPicker({
  starting,
  waking: startWaking,
  error,
  onStart,
}: {
  /** The id of the scenario being started, or null. */
  starting: string | null;
  /** Starting the conversation is taking long (the hook's own watch of that request). */
  waking: boolean;
  /** An error from starting a conversation, shown under the lead. */
  error: string | null;
  onStart: (scenarioId: string) => void;
}) {
  const [scenarios, setScenarios] = useState<Scenario[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { waking: listWaking, watch } = useWaking();

  useEffect(() => {
    let cancelled = false;
    // The list is the first request a visitor's browser makes: it is the one that meets a sleeping API.
    watch(listScenarios()).then(
      (list) => {
        if (!cancelled) setScenarios(list);
      },
      (failure: unknown) => {
        if (!cancelled) setLoadError(describeError(failure));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [watch]);

  const shownError = error ?? loadError;

  return (
    <main className="mx-auto max-w-[1120px] px-4 pt-[30px] pb-16 min-[900px]:px-6 min-[900px]:pt-11">
      <h1 className="max-w-[27em] text-[27px] leading-[1.18] font-semibold tracking-[-0.018em] text-balance min-[900px]:text-[34px]">
        Um agente de IA que resolve problemas de voo e só paga um reembolso alto se uma pessoa
        aprovar.
      </h1>
      <p className="mt-3 max-w-[60ch] text-[17px] text-tinta-2">
        Agente em LangGraph com RAG, human-in-the-loop e estado salvo em PostgreSQL. A companhia é
        fictícia, as regras são as da ANAC e o passageiro é você.
      </p>
      {/* For a visitor from abroad: the agent answers in Portuguese, and the README is in English. */}
      <p lang="en" className="mt-2 max-w-[60ch] text-[14px] text-tinta-2">
        Demo in Portuguese: it follows Brazil&apos;s aviation rules (ANAC Resolution 400).{" "}
        <a
          href={`${REPO_URL}#readme`}
          target="_blank"
          rel="noopener"
          className="font-medium text-tinta underline-offset-2 hover:underline"
        >
          English overview on GitHub →
        </a>
      </p>

      {shownError && (
        <p role="alert" className="mt-6 text-[14px] font-medium text-recusado">
          {shownError}
        </p>
      )}
      {starting !== null && (
        <p role="status" className="mt-6 text-[14px] text-tinta-2">
          Abrindo o atendimento…
        </p>
      )}
      {(listWaking || startWaking) && (
        <div className="mt-6">
          <WakingNotice />
        </div>
      )}

      {scenarios && (
        <>
          <h2 className="mt-8 text-[18px] font-semibold">Escolha um caso de teste</h2>
          <ul className="mt-3.5 grid grid-cols-1 gap-4 min-[900px]:grid-cols-2">
            {scenarios.map((scenario, index) => (
              <li key={scenario.id} className="grid">
                <button
                  type="button"
                  data-scenario-id={scenario.id}
                  disabled={starting !== null}
                  onClick={() => onStart(scenario.id)}
                  className="grid h-full cursor-pointer content-start gap-[18px] rounded-cartao border border-borda bg-superficie px-6 py-[22px] text-left shadow-cartao hover:border-tinta disabled:cursor-wait disabled:opacity-70"
                >
                  <Route origin={scenario.origin} destination={scenario.destination} />
                  <span>
                    <span className="block text-[14px] font-medium text-tinta-2">
                      Caso {index + 1}
                    </span>
                    <span className="block text-[19px] font-semibold">{scenario.title}</span>
                    <span className="mt-1 block text-[15px] text-tinta-2">
                      {scenario.description}
                    </span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </main>
  );
}
