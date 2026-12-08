import { InfoIcon } from "./icons";

/** Shown when the first request is slow: a free-tier API sleeps and takes a few seconds to wake. */
export function WakingNotice() {
  return (
    <p role="status" className="flex items-center gap-2 text-[14px] text-tinta-2">
      <InfoIcon />A demo está acordando. A primeira resposta pode levar alguns segundos.
    </p>
  );
}
