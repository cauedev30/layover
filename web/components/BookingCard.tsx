import type { ConversationView } from "@/lib/api";
import { bookingSituation } from "@/lib/conversation";
import { formatBRL, formatDate } from "@/lib/format";
import { Route } from "./Route";
import { StatusPill } from "./StatusPill";

export function BookingCard({ booking }: { booking: ConversationView["booking"] }) {
  const situation = bookingSituation(booking);

  return (
    <section
      aria-label="Sua reserva"
      className="overflow-hidden rounded-bloco border border-borda bg-superficie shadow-cartao"
    >
      <div className="px-[22px] pt-5 pb-[22px]">
        <div className="mb-5 flex items-center justify-between text-[14px] text-tinta-2">
          <span>
            Reserva <b className="font-code text-[15px] font-bold text-tinta">{booking.code}</b>
          </span>
          <StatusPill tone={situation.tone}>{situation.label}</StatusPill>
        </div>
        <Route origin={booking.flight.origin} destination={booking.flight.destination} />
      </div>
      {/* The perforation: a dashed line with a notch cut into each edge, in the page colour. */}
      <div aria-hidden="true" className="relative mx-3.5 border-t-2 border-dashed border-borda">
        <span className="absolute -top-2.5 -left-6 size-[18px] rounded-full border border-borda bg-fundo" />
        <span className="absolute -top-2.5 -right-6 size-[18px] rounded-full border border-borda bg-fundo" />
      </div>
      <dl className="grid grid-cols-2 gap-x-3 gap-y-4 px-[22px] pt-5 pb-[22px]">
        <Fact label="Passageiro(a)">{booking.passenger_name}</Fact>
        <Fact label="Voo">
          <span className="font-code font-bold tracking-[0.02em]">{booking.flight.number}</span>
        </Fact>
        <Fact label="Tarifa">{formatBRL(booking.fare_cents)}</Fact>
        <Fact label="Compra">{formatDate(booking.purchased_at)}</Fact>
      </dl>
    </section>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-[13px] text-tinta-2">{label}</dt>
      <dd className="mt-0.5 font-semibold">{children}</dd>
    </div>
  );
}
