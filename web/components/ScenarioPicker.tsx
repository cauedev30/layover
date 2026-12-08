"use client";

import { useEffect, useState } from "react";
import { describeError, listScenarios } from "@/lib/api";
import type { Scenario } from "@/lib/api";
import { Route } from "./Route";
import { WakingNotice } from "./WakingNotice";

const WAKING_AFTER_MS = 3000;

export function ScenarioPicker({
  starting,
  error,
  onStart,
}: {
  /** The id of the scenario being started, or null. */
  starting: string | null;
  /** An error from starting a conversation, shown under the lead. */
  error: string | null;
  onStart: (scenarioId: string) => void;
}) {
  const [scenarios, setScenarios] = useState<Scenario[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [slow, setSlow] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // The list is the first request a visitor's browser makes: say so if the API is asleep.
    const timer = setTimeout(() => setSlow(true), WAKING_AFTER_MS);
    listScenarios().then(
      (list) => {
        if (cancelled) return;
        clearTimeout(timer);
        setSlow(false);
        setScenarios(list);
      },
      (failure: unknown) => {
        if (cancelled) return;
        clearTimeout(timer);
        setSlow(false);
        setLoadError(describeError(failure));
      },
    );
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);

  const shownError = error ?? loadError;

  return (
    <main className="mx-auto max-w-[1120px] px-6 pt-10 pb-16">
      <h1 className="text-[26px] leading-[1.2] font-semibold tracking-[-0.015em] min-[640px]:text-[32px]">
        O que aconteceu com o seu voo?
      </h1>
      <p className="mt-2 max-w-[56ch] text-[17px] text-tinta-2">
        Você faz o papel do passageiro. Escolha uma situação e converse com o atendimento da
        Layover.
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
      {slow && (
        <div className="mt-6">
          <WakingNotice />
        </div>
      )}

      {scenarios && (
        <ul className="mt-8 grid grid-cols-1 gap-4 min-[900px]:grid-cols-2">
          {scenarios.map((scenario) => (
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
                  <span className="block text-[19px] font-semibold">{scenario.title}</span>
                  <span className="mt-1 block text-[15px] text-tinta-2">
                    {scenario.description}
                  </span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </main>
  );
}
