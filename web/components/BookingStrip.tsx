import type { ConversationView } from "@/lib/api";
import { bookingSituation } from "@/lib/conversation";
import { formatBRL, formatDayTime } from "@/lib/format";
import { StatusPill } from "./StatusPill";

/** The one scenario where the purchase date is what gives the right (the 24-hour withdrawal). */
const SHOWS_PURCHASE = "withdrawal-24h";

const MINUTE_MS = 60_000;

/** A delayed flight leaves at its contracted departure plus the delay; the chat says that time too. */
function departureLabel(flight: ConversationView["booking"]["flight"]): string {
  if (flight.status !== "DELAYED") return `Partida ${formatDayTime(flight.departure)}`;
  const expected = new Date(Date.parse(flight.departure) + flight.delay_minutes * MINUTE_MS);
  return `Partida prevista ${formatDayTime(expected.toISOString())}`;
}

/**
 * The booking as one thin card above the chat: who the visitor is playing, the route and the price on the left, and
 * behind a dashed edge (like a ticket stub) the code and the situation. Below 900 px the stub stacks, aligned right.
 */
export function BookingStrip({
  booking,
  scenarioId,
}: {
  booking: ConversationView["booking"];
  scenarioId: string;
}) {
  const situation = bookingSituation(booking);

  return (
    <section
      aria-label="Sua reserva"
      className="flex items-center rounded-cartao border border-borda bg-superficie text-[14px] shadow-cartao"
    >
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-4 gap-y-1 px-[18px] py-[13px] text-tinta-2">
        <b className="font-code text-[17px] font-bold tracking-[0.02em] text-tinta">
          {booking.flight.origin}
          <span aria-hidden="true"> → </span>
          <span className="sr-only"> para </span>
          {booking.flight.destination}
        </b>
        <span>
          Você é <b className="font-semibold text-tinta">{booking.passenger_name}</b>
        </span>
        <span>{formatBRL(booking.fare_cents)}</span>
        <span>{departureLabel(booking.flight)}</span>
        {scenarioId === SHOWS_PURCHASE && <span>Comprada em {formatDayTime(booking.purchased_at)}</span>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1 self-stretch justify-center border-l-2 border-dashed border-borda px-[18px] py-[13px] min-[900px]:flex-row min-[900px]:items-center min-[900px]:gap-3">
        <span className="font-code font-bold tracking-[0.02em]">
          <span className="sr-only">Reserva </span>
          {booking.code}
        </span>
        <StatusPill tone={situation.tone}>{situation.label}</StatusPill>
      </div>
    </section>
  );
}
