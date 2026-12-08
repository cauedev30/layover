const CITIES: Record<string, string> = {
  GRU: "São Paulo",
  REC: "Recife",
  CNF: "Belo Horizonte",
  POA: "Porto Alegre",
  SSA: "Salvador",
  BSB: "Brasília",
};

/** The city an airport code serves, or null for a code the demo does not know. */
export function cityOf(code: string): string | null {
  return Object.hasOwn(CITIES, code) ? CITIES[code] : null;
}
