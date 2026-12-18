import type { Page } from "./Sidebar";

/** The circular quick-launch ring from the K.A.R.A.-style mock-up: one segment per section, around the core. */
const SEGMENTS: [Page, string][] = [
  ["chat", "Chat"],
  ["memory", "Memory"],
  ["projects", "Projects"],
  ["study", "Study"],
  ["radar", "Radar"],
  ["claude", "Coding"],
  ["factory", "Agents"],
  ["crew", "Flows"],
  ["brain", "Brain"],
  ["settings", "Setup"],
];

const R_IN = 78;
const R_OUT = 128;
const GAP = 0.025; // radians between segments

const pt = (r: number, a: number) => `${(150 + r * Math.cos(a)).toFixed(2)} ${(150 + r * Math.sin(a)).toFixed(2)}`;

function segmentPath(i: number, n: number) {
  const step = (Math.PI * 2) / n;
  const a0 = -Math.PI / 2 + i * step + GAP;
  const a1 = -Math.PI / 2 + (i + 1) * step - GAP;
  return `M ${pt(R_IN, a0)} L ${pt(R_OUT, a0)} A ${R_OUT} ${R_OUT} 0 0 1 ${pt(R_OUT, a1)} L ${pt(R_IN, a1)} A ${R_IN} ${R_IN} 0 0 0 ${pt(R_IN, a0)} Z`;
}

export default function RadialMenu({
  onNavigate,
  active = false,
  children,
}: {
  onNavigate: (p: Page) => void;
  /** the core glows while JARVIS is speaking or thinking */
  active?: boolean;
  children?: React.ReactNode;
}) {
  const n = SEGMENTS.length;
  return (
    <div className="relative mx-auto aspect-square w-full max-w-[300px]">
      <svg viewBox="0 0 300 300" className="absolute inset-0 h-full w-full" role="menu" aria-label="Quick launch">
        <circle cx="150" cy="150" r="146" fill="none" stroke="#ff3b4f" strokeOpacity="0.25" strokeDasharray="2 5" className="hud-spin" style={{ transformOrigin: "150px 150px" }} />
        <circle cx="150" cy="150" r="138" fill="none" stroke="#ff3b4f" strokeOpacity="0.15" />
        {SEGMENTS.map(([page, label], i) => {
          const mid = -Math.PI / 2 + ((i + 0.5) * Math.PI * 2) / n;
          const [tx, ty] = [150 + ((R_IN + R_OUT) / 2) * Math.cos(mid), 150 + ((R_IN + R_OUT) / 2) * Math.sin(mid)];
          return (
            <g
              key={page}
              className="rm-item"
              role="menuitem"
              tabIndex={0}
              aria-label={`Open ${label} section`}
              onClick={() => onNavigate(page)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onNavigate(page);
                }
              }}
            >
              <path className="rm-seg" d={segmentPath(i, n)} />
              <text className="rm-text" x={tx} y={ty} textAnchor="middle" dominantBaseline="middle">
                {label}
              </text>
            </g>
          );
        })}
        <circle cx="150" cy="150" r="70" fill="none" stroke="#ff3b4f" strokeOpacity="0.35" />
      </svg>
      <div
        className={`core-orb absolute left-1/2 top-1/2 flex h-[34%] w-[34%] -translate-x-1/2 -translate-y-1/2 items-center justify-center ${active ? "core-active" : ""}`}
      >
        {children}
      </div>
    </div>
  );
}
