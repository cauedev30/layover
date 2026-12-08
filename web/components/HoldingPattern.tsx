/**
 * The animated holding pattern: a dot flies the oval, 4 s per lap. It marks the one moment the
 * agent waits for a human, and it is the only motion the page makes on its own.
 */
export function HoldingPattern() {
  return (
    <svg width="48" height="32" viewBox="0 0 48 32" aria-hidden="true" className="shrink-0">
      <path
        d="M14 6 H34 A10 10 0 0 1 34 26 H14 A10 10 0 0 1 14 6 Z"
        fill="none"
        stroke="#D6DEE4"
        strokeWidth={3}
      />
      <circle
        className="holding-dot"
        r="4.5"
        fill="#F2C230"
        stroke="#14304A"
        strokeWidth={1.5}
      />
    </svg>
  );
}
