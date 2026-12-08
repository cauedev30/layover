import { cityOf } from "@/lib/airports";
import { PlaneIcon } from "./icons";

function End({ code, align }: { code: string; align: "left" | "right" }) {
  const city = cityOf(code);
  return (
    <span className={`block ${align === "right" ? "text-right" : ""}`}>
      <b className="block font-code text-[28px] leading-none font-bold tracking-[0.02em]">{code}</b>
      {city && <span className="mt-1 block text-[13px] text-tinta-2">{city}</span>}
    </span>
  );
}

/**
 * Origin and destination as on a boarding pass: B612 codes, the city under each, a dashed line
 * between. Spans only, so it can sit inside a button.
 */
export function Route({ origin, destination }: { origin: string; destination: string }) {
  return (
    <span className="grid grid-cols-[auto_1fr_auto] items-center gap-3">
      <End code={origin} align="left" />
      <span className="flex items-center gap-1.5 text-tinta-2" aria-hidden="true">
        <span className="flex-1 border-t-[1.5px] border-dashed border-borda" />
        <PlaneIcon className="rotate-90" />
        <span className="flex-1 border-t-[1.5px] border-dashed border-borda" />
      </span>
      <End code={destination} align="right" />
    </span>
  );
}
