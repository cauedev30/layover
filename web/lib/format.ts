// Everything a visitor reads is pt-BR. Times use the browser's time zone unless a test pins one.

// Intl puts a non-breaking space (or a narrow one) after "R$"; a regular space keeps tests stable.
function plainSpaces(text: string): string {
  return text.replace(/[\u00a0\u202f]/g, " ");
}

const BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const USD = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "USD",
  currencyDisplay: "narrowSymbol",
  minimumFractionDigits: 4,
  maximumFractionDigits: 4,
});

/** Integer cents to "R$ 1.240,00". */
export function formatBRL(cents: number): string {
  return plainSpaces(BRL.format(cents / 100));
}

/** A dollar amount with four decimals: "US$ 0,0021". */
export function formatUSD(value: number): string {
  // `narrowSymbol` would give "$"; the screen says "US$" so it is not mistaken for reais.
  return plainSpaces(USD.format(value)).replace(/^\$/, "US$");
}

/** Minutes of delay as "40 min", "5 h" or "5 h 30 min". */
export function formatDelay(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

function parts(iso: string, timeZone?: string): Record<string, string> {
  const formatted = new Intl.DateTimeFormat("pt-BR", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).formatToParts(new Date(iso));
  return Object.fromEntries(formatted.map((part) => [part.type, part.value]));
}

/** "14:32" */
export function formatTime(iso: string, timeZone?: string): string {
  const p = parts(iso, timeZone);
  return `${p.hour}:${p.minute}`;
}

/** "07/12 às 14:32" */
export function formatDayTime(iso: string, timeZone?: string): string {
  const p = parts(iso, timeZone);
  return `${p.day}/${p.month} às ${p.hour}:${p.minute}`;
}

/** "07/11/2026" */
export function formatDate(iso: string, timeZone?: string): string {
  const p = parts(iso, timeZone);
  return `${p.day}/${p.month}/${p.year}`;
}

/**
 * The legal basis as a sentence fragment. A message carries a bare number ("21", "25-A"); an
 * approval carries "Art. 21, I". Both become "Resolução 400, art. …".
 */
export function formatArticle(article: string): string {
  const bare = article.trim().replace(/^art(?:igo|\.)?\s*/i, "");
  return `Resolução 400, art. ${bare}`;
}

/** A count with pt-BR thousands: "3.412". */
export function formatTokens(count: number): string {
  return new Intl.NumberFormat("pt-BR").format(count);
}

/** Milliseconds as seconds with one decimal: "4,2 s". */
export function formatSeconds(milliseconds: number): string {
  const seconds = new Intl.NumberFormat("pt-BR", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  }).format(milliseconds / 1000);
  return `${seconds} s`;
}

/** How long the graph waited for a human: "45 s", "3 min 30 s", "1 h 2 min". */
export function formatWaited(totalSeconds: number): string {
  const seconds = Math.round(totalSeconds);
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = seconds % 60;
  // Past an hour the seconds are noise.
  const pieces: [number, string][] =
    hours > 0
      ? [
          [hours, "h"],
          [minutes, "min"],
        ]
      : [
          [minutes, "min"],
          [rest, "s"],
        ];
  const shown = pieces.filter(([amount]) => amount > 0).map(([amount, unit]) => `${amount} ${unit}`);
  return shown.length > 0 ? shown.join(" ") : "0 s";
}
