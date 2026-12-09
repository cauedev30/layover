// Inline SVG icons: no icon library. All are decorative (aria-hidden); the text next to them carries the meaning.

type IconProps = { size?: number; className?: string };

function stroked(size: number, className: string | undefined, children: React.ReactNode) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {children}
    </svg>
  );
}

export function PlaneIcon({ size = 18, className }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      aria-hidden="true"
      className={className}
    >
      <path
        d="M21 16v-2l-8-5V3.5a1.5 1.5 0 0 0-3 0V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5z"
        fill="currentColor"
      />
    </svg>
  );
}

export function ExternalIcon({ size = 14, className }: IconProps) {
  return stroked(
    size,
    className,
    <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />,
  );
}

export function DocumentIcon({ size = 14, className }: IconProps) {
  return stroked(
    size,
    className,
    <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8zM14 3v5h5M9 13h6M9 17h6" />,
  );
}

export function InfoIcon({ size = 16, className }: IconProps) {
  return stroked(
    size,
    className,
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 11v6M12 7.5v.5" />
    </>,
  );
}

export function SendIcon({ size = 18, className }: IconProps) {
  return stroked(size, className, <path d="M4 12h15M13 6l6 6-6 6" strokeWidth={2.2} />);
}

/** The holding pattern (the oval a plane flies while it waits for clearance): the logo. */
export function HoldingPatternIcon({
  width = 34,
  className,
}: {
  width?: number;
  className?: string;
}) {
  return (
    <svg
      width={width}
      height={(width * 32) / 48}
      viewBox="0 0 48 32"
      aria-hidden="true"
      className={className}
    >
      <path
        d="M14 6 H34 A10 10 0 0 1 34 26 H14 A10 10 0 0 1 14 6 Z"
        fill="none"
        stroke="currentColor"
        strokeWidth={3}
      />
      <circle cx="34" cy="6" r="4" fill="#F2C230" />
    </svg>
  );
}

/** The chevron of a button that opens and closes something. It points down; turn it with a class. */
export function ChevronIcon({ size = 16, className }: IconProps) {
  return stroked(size, className, <path d="M6 9l6 6 6-6" />);
}

export function BackIcon({ size = 18, className }: IconProps) {
  return stroked(size, className, <path d="M15 6l-6 6 6 6" strokeWidth={2.2} />);
}

// The marks at the start of each step in the Bastidores panel.

/** The model: a speech bubble. */
export function ModelMark({ size = 12, className }: IconProps) {
  return stroked(size, className, <path d="M5 6h14v9H10l-4 3v-3H5z" />);
}

/** A tool: a wrench. */
export function ToolMark({ size = 12, className }: IconProps) {
  return stroked(
    size,
    className,
    <path d="M14.5 5.5a4 4 0 0 0-5 5L4 16l4 4 5.5-5.5a4 4 0 0 0 5-5l-2.5 2.5-2.5-.5-.5-2.5z" />,
  );
}

/** The rule search: a magnifying glass. */
export function SearchMark({ size = 12, className }: IconProps) {
  return stroked(
    size,
    className,
    <>
      <circle cx="10.5" cy="10.5" r="5.5" />
      <path d="M15 15l5 5" />
    </>,
  );
}

/** The policy: code brackets, because the code decides. */
export function CodeMark({ size = 12, className }: IconProps) {
  return stroked(size, className, <path d="M9 7l-5 5 5 5M15 7l5 5-5 5" strokeWidth={2.2} />);
}

/** The human's decision: a person. */
export function PersonMark({ size = 12, className }: IconProps) {
  return stroked(
    size,
    className,
    <>
      <circle cx="12" cy="8" r="3.5" />
      <path d="M5 20c1-4 4-5.5 7-5.5s6 1.5 7 5.5" />
    </>,
  );
}

export function CheckMark({ size = 12, className }: IconProps) {
  return stroked(size, className, <path d="M5 12.5l4.5 4.5L19 7.5" strokeWidth={2.4} />);
}

export function CrossMark({ size = 12, className }: IconProps) {
  return stroked(size, className, <path d="M7 7l10 10M17 7L7 17" strokeWidth={2.4} />);
}
