// HUD building blocks: glass modules, the reactor mark, the live clock and the activity telemetry chart.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import type { ActivityEntry } from "../lib/api";

type Tone = "ok" | "warn" | "danger" | "accent" | "muted";
const TONE: Record<Tone, string> = {
  ok: "text-ok",
  warn: "text-warn",
  danger: "text-danger",
  accent: "text-accent",
  muted: "text-muted",
};

/** A glass module with an M-0X code, a status tag, a big title and its content. */
export function HudModule({
  code,
  title,
  subtitle,
  tag,
  tagTone = "accent",
  className = "",
  children,
}: {
  code: string;
  title: string;
  subtitle?: string;
  tag?: string;
  tagTone?: Tone;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div className={`hud-module flex min-h-0 min-w-0 flex-col p-4 md:p-5 ${className}`}>
      <div className="relative mb-3 flex items-center justify-between gap-3">
        <span className="hud-label text-accent/80">{code}</span>
        {tag && (
          <span className={`hud-label flex items-center gap-1.5 ${TONE[tagTone]}`}>
            <span className="hud-pulse inline-block h-1.5 w-1.5 rounded-full bg-current" aria-hidden />
            {tag}
          </span>
        )}
      </div>
      <div className="relative mb-4">
        <p className="hud-title text-2xl md:text-3xl" aria-hidden>
          {title}
        </p>
        {subtitle && <p className="mt-1.5 text-xs text-muted">{subtitle}</p>}
        <div className="mt-3 h-px bg-gradient-to-r from-accent/60 via-accent/15 to-transparent" aria-hidden />
      </div>
      <div className="relative flex min-h-0 flex-1 flex-col">{children}</div>
    </div>
  );
}

/** A labelled headline number (stat tile). */
export function HudStat({ label, value, tone = "accent" }: { label: string; value: ReactNode; tone?: Tone }) {
  return (
    <div className="min-w-0">
      <p className="hud-label">{label}</p>
      <p className={`hud-number mt-1 text-3xl ${TONE[tone]}`}>{value}</p>
    </div>
  );
}

/** The JARVIS mark: two counter-rotating segmented rings around a glowing core. */
export function ReactorMark({ size = 40, spin = true, active = false }: { size?: number; spin?: boolean; active?: boolean }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden className={`shrink-0 text-accent ${active ? "hud-speaking" : ""}`}>
      <g className={spin ? "hud-spin" : ""} style={{ transformOrigin: "24px 24px" }}>
        <circle cx="24" cy="24" r="21" fill="none" stroke="currentColor" strokeWidth="1.5" strokeDasharray="10 4" opacity="0.8" />
      </g>
      <g className={spin ? "hud-spin-rev" : ""} style={{ transformOrigin: "24px 24px" }}>
        <circle cx="24" cy="24" r="15" fill="none" stroke="currentColor" strokeWidth="1" strokeDasharray="3 3" opacity="0.6" />
      </g>
      <polygon points="24,13 33.5,18.5 33.5,29.5 24,35 14.5,29.5 14.5,18.5" fill="none" stroke="currentColor" strokeWidth="1.2" />
      <circle cx="24" cy="24" r="4.5" fill="currentColor" opacity="0.9" />
    </svg>
  );
}

/** HH:MM:SS plus the date, ticking every second. */
export function HudClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(t);
  }, []);
  const time = now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
  const date = now.toLocaleDateString([], { weekday: "short", day: "2-digit", month: "short" });
  return (
    <div className="text-right leading-none" aria-label={`Time ${time}`}>
      <p className="hud-number hud-glow-text text-lg text-accent">{time}</p>
      <p className="hud-label mt-1 text-[10px]">{date}</p>
    </div>
  );
}

const BUCKETS = 30; // 30 x 2 minutes = the last hour
const BUCKET_MS = 2 * 60 * 1000;

/** Events per 2-minute bucket over the last hour, oldest first. */
export function activityBuckets(entries: ActivityEntry[], now = Date.now()): number[] {
  const counts = new Array(BUCKETS).fill(0);
  const start = now - BUCKETS * BUCKET_MS;
  for (const e of entries) {
    const t = new Date(e.ts).getTime();
    if (!isFinite(t) || t < start || t > now) continue;
    counts[Math.min(BUCKETS - 1, Math.floor((t - start) / BUCKET_MS))]++;
  }
  return counts;
}

/**
 * Telemetry: activity over the last hour as a single 2px line with a faint area. One series, so no legend - the
 * label names it. Hovering a point shows its count and time; screen readers get a text summary.
 */
export function Telemetry({ entries }: { entries: ActivityEntry[] }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30000);
    return () => clearInterval(t);
  }, []);
  const counts = useMemo(() => activityBuckets(entries, now), [entries, now]);
  const [hover, setHover] = useState<number | null>(null);

  const W = 300;
  const H = 64;
  const max = Math.max(4, ...counts);
  const x = (i: number) => (i / (BUCKETS - 1)) * W;
  const y = (v: number) => H - 3 - (v / max) * (H - 10);
  const line = counts.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const total = counts.reduce((a, b) => a + b, 0);
  const peak = Math.max(...counts);
  const label = (i: number) =>
    new Date(now - (BUCKETS - 1 - i) * BUCKET_MS).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  return (
    <figure className="m-0" aria-label={`Activity telemetry: ${total} events in the last hour, peak ${peak} per 2 minutes`}>
      <div className="mb-1 flex items-baseline justify-between">
        <figcaption className="hud-label">Telemetry - events / hr</figcaption>
        <span className="hud-number text-sm text-ink">{total}</span>
      </div>
      <div className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="block h-16 w-full" aria-hidden>
          <defs>
            <linearGradient id="hud-tele-fill" x1="0" x2="0" y1="0" y2="1">
              <stop offset="0" stopColor="currentColor" stopOpacity="0.28" />
              <stop offset="1" stopColor="currentColor" stopOpacity="0" />
            </linearGradient>
          </defs>
          {[0.33, 0.66].map((f) => (
            <line key={f} x1="0" x2={W} y1={H * f} y2={H * f} stroke="rgb(138 167 189 / 0.15)" strokeWidth="1" vectorEffect="non-scaling-stroke" />
          ))}
          <g className="text-accent">
            <path d={`${line} L${W},${H} L0,${H} Z`} fill="url(#hud-tele-fill)" />
            <path d={line} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
            {hover !== null && (
              <>
                <line x1={x(hover)} x2={x(hover)} y1="0" y2={H} stroke="currentColor" strokeOpacity="0.4" strokeWidth="1" vectorEffect="non-scaling-stroke" />
                <circle cx={x(hover)} cy={y(counts[hover])} r="3" fill="currentColor" />
              </>
            )}
          </g>
          {counts.map((_, i) => (
            <rect
              key={i}
              x={x(i) - W / BUCKETS / 2}
              y="0"
              width={W / BUCKETS}
              height={H}
              fill="transparent"
              onMouseEnter={() => setHover(i)}
              onMouseLeave={() => setHover(null)}
            />
          ))}
        </svg>
        {hover !== null && (
          <div
            className="pointer-events-none absolute -top-7 rounded border border-line bg-bg/90 px-2 py-0.5 font-mono text-[11px] text-ink"
            style={{ left: `${Math.min(80, Math.max(0, (hover / (BUCKETS - 1)) * 100 - 10))}%` }}
          >
            {label(hover)} - {counts[hover]} event{counts[hover] === 1 ? "" : "s"}
          </div>
        )}
      </div>
      <div className="mt-0.5 flex justify-between font-mono text-[10px] text-muted">
        <span>-60m</span>
        <span>now</span>
      </div>
    </figure>
  );
}
