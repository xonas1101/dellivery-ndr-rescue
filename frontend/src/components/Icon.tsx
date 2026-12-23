// A handful of 16px line icons drawn for this console. Decorative unless `label` is given.
const PATHS = {
  check: "M3.5 8.5l3 3 6-7",
  back: "M10 3.5L5.5 8l4.5 4.5",
  trace: "M4 2.5v11M4 4.5h6M4 8h8M4 11.5h5",
  close: "M4 4l8 8M12 4l-8 8",
  retry: "M12.5 6A5 5 0 1 0 13 9M12.5 2.5V6H9",
  hand: "M8 2.5v6M5.5 4v5M10.5 4v5M3 7.5v2a5 5 0 0 0 10 0V5.5",
  mic: "M8 2a2 2 0 0 0-2 2v4a2 2 0 0 0 4 0V4a2 2 0 0 0-2-2M3.5 7.5a4.5 4.5 0 0 0 9 0M8 12v2.5",
  stop: "M4.5 4.5h7v7h-7z",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, label, size = 16 }: { name: IconName; label?: string; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden={label ? undefined : true}
      role={label ? "img" : undefined}
      aria-label={label}
      focusable="false"
      className="icon"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}
