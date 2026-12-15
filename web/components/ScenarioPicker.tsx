"use client";

import { useEffect, useState } from "react";
import { describeError, listScenarios } from "@/lib/api";
import { useWaking } from "@/lib/useWaking";
import type { Scenario } from "@/lib/api";
import { Route } from "./Route";
import { WakingNotice } from "./WakingNotice";

/** The scenario a first-time visitor should start with: the one that ends in the human approval. */
const START_HERE_ID = "delay-5h";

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
        A companhia aérea é fictícia, as regras são as da ANAC. Faça o papel do passageiro e
        acompanhe cada passo do agente.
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
        <ul className="mt-8 grid grid-cols-1 gap-4 min-[900px]:grid-cols-2">
          {scenarios.map((scenario) => {
            const startHere = scenario.id === START_HERE_ID;
            return (
              <li key={scenario.id} className="grid">
                <button
                  type="button"
                  data-scenario-id={scenario.id}
                  disabled={starting !== null}
                  onClick={() => onStart(scenario.id)}
                  className={`grid h-full cursor-pointer content-start gap-[18px] rounded-cartao bg-superficie text-left shadow-cartao hover:border-tinta disabled:cursor-wait disabled:opacity-70 ${
                    // The strong border takes 1px more on each side, so the padding gives 1px back.
                    startHere
                      ? "border-2 border-tinta px-[23px] py-[21px]"
                      : "border border-borda px-6 py-[22px]"
                  }`}
                >
                  <Route origin={scenario.origin} destination={scenario.destination} />
                  <span>
                    <span className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                      <span className="text-[19px] font-semibold">{scenario.title}</span>
                      {startHere && (
                        <span className="rounded-etiqueta bg-tinta px-2.5 py-1 text-[13px] font-semibold whitespace-nowrap text-white">
                          Comece por aqui
                        </span>
                      )}
                    </span>
                    <span className="mt-1 block text-[15px] text-tinta-2">
                      {scenario.description}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </main>
  );
}
