import { lazy, Suspense, useEffect, useState } from "react";
import { modelExists } from "../lib/avatarModel";

const Avatar3D = lazy(() => import("./Avatar3D"));

/** JARVIS's animated male avatar (v1.20): a stylised figure drawn in SVG. It breathes and blinks always,
 *  and nods, moves its mouth and shows a voice meter while JARVIS is speaking. No images or network needed. */
export type AvatarState = "idle" | "speaking" | "thinking" | "offline";

export function AvatarDrawing({ state = "idle", className = "" }: { state?: AvatarState; className?: string }) {
  const rim = state === "offline" ? "#6b4a4e" : "#ff3b4f";
  return (
    <svg
      viewBox="0 0 200 340"
      role="img"
      aria-label={`JARVIS avatar, ${state}`}
      className={`${state === "speaking" ? "av-speaking" : ""} ${className}`}
    >
      <defs>
        <linearGradient id="av-skin" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#c9a08c" />
          <stop offset="1" stopColor="#8d6656" />
        </linearGradient>
        <linearGradient id="av-jacket" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#2a2a30" />
          <stop offset="1" stopColor="#0f0f12" />
        </linearGradient>
        <radialGradient id="av-halo" cx="50%" cy="38%" r="55%">
          <stop offset="0" stopColor={rim} stopOpacity="0.28" />
          <stop offset="1" stopColor={rim} stopOpacity="0" />
        </radialGradient>
        <clipPath id="av-clip">
          <rect x="0" y="0" width="200" height="340" />
        </clipPath>
      </defs>

      <ellipse cx="100" cy="120" rx="100" ry="130" fill="url(#av-halo)" />

      <g className="av-body">
        {/* shoulders and jacket */}
        <path d="M18 340 L24 282 Q30 246 74 232 L126 232 Q170 246 176 282 L182 340 Z" fill="url(#av-jacket)" stroke={rim} strokeOpacity="0.5" />
        <path d="M74 232 L100 300 L126 232" fill="#17171b" stroke={rim} strokeOpacity="0.6" />
        <path d="M100 262 L100 340" stroke={rim} strokeOpacity="0.55" />
        <path d="M44 296 L44 340 M156 296 L156 340" stroke={rim} strokeOpacity="0.35" />
        {/* neck */}
        <path d="M84 196 L84 236 Q100 252 116 236 L116 196 Z" fill="#9b7260" />
        <path d="M84 222 Q100 238 116 222 L116 236 Q100 252 84 236 Z" fill="#00000040" />

        {/* head */}
        <g className="av-head">
          <path d="M58 118 Q58 54 100 54 Q142 54 142 118 Q142 178 118 198 Q100 212 82 198 Q58 178 58 118 Z" fill="url(#av-skin)" />
          {/* ears */}
          <path d="M58 118 Q48 120 50 138 Q54 148 60 142 Z" fill="#a37b69" />
          <path d="M142 118 Q152 120 150 138 Q146 148 140 142 Z" fill="#a37b69" />
          {/* hair: short, swept up */}
          <path
            d="M54 112 Q46 52 98 40 Q150 42 148 108 Q144 84 124 78 Q104 70 80 80 Q62 88 54 112 Z"
            fill="#15151a"
            stroke={rim}
            strokeOpacity="0.55"
          />
          <path d="M72 62 Q96 44 130 60" stroke="#2b2b33" strokeWidth="3" fill="none" strokeLinecap="round" />
          {/* brows */}
          <path d="M70 108 Q82 102 94 108" stroke="#15151a" strokeWidth="4" fill="none" strokeLinecap="round" />
          <path d="M106 108 Q118 102 130 108" stroke="#15151a" strokeWidth="4" fill="none" strokeLinecap="round" />
          {/* eyes */}
          <g className="av-eye">
            <ellipse cx="82" cy="123" rx="7" ry="4.5" fill="#f4eeee" />
            <ellipse cx="118" cy="123" rx="7" ry="4.5" fill="#f4eeee" />
            <circle cx="83" cy="123" r="3.3" fill={state === "offline" ? "#5a4a4c" : "#ff3b4f"} />
            <circle cx="119" cy="123" r="3.3" fill={state === "offline" ? "#5a4a4c" : "#ff3b4f"} />
            <circle cx="83" cy="123" r="1.3" fill="#120406" />
            <circle cx="119" cy="123" r="1.3" fill="#120406" />
          </g>
          {/* nose */}
          <path d="M100 126 L96 150 Q100 154 106 150" stroke="#6e4b3d" strokeWidth="2" fill="none" strokeLinecap="round" />
          {/* jaw stubble shading */}
          <path d="M70 160 Q100 214 130 160 Q124 190 100 200 Q76 190 70 160 Z" fill="#00000022" />
          {/* mouth */}
          <ellipse className="av-mouth" cx="100" cy="174" rx="12" ry="6" fill="#3a0f14" />
          <path d="M90 174 Q100 178 110 174" stroke="#5a2a2e" strokeWidth="1.5" fill="none" />
        </g>
      </g>

      {/* HUD overlay: a scan line, and a voice meter under the figure */}
      <g clipPath="url(#av-clip)" opacity="0.55">
        <rect className="av-scan" x="0" y="0" width="200" height="2" fill={rim} />
      </g>
      <g aria-hidden>
        {[70, 80, 90, 100, 110, 120, 130].map((x, i) => (
          <rect key={x} className="av-bar" x={x - 2} y="314" width="4" height="18" rx="1" fill={rim} style={{ animationDelay: `${i * 0.08}s` }} />
        ))}
      </g>
    </svg>
  );
}

/** The avatar: the 3D model in public/avatar/jarvis.glb when there is one, otherwise the drawing above. */
export default function Avatar({ state = "idle", className = "" }: { state?: AvatarState; className?: string }) {
  const [mode, setMode] = useState<"checking" | "3d" | "drawing">("checking");
  useEffect(() => {
    let alive = true;
    modelExists().then((ok) => alive && setMode(ok ? "3d" : "drawing"));
    return () => {
      alive = false;
    };
  }, []);
  if (mode === "3d")
    return (
      <Suspense fallback={<AvatarDrawing state={state} className={className} />}>
        <Avatar3D state={state} className={className} onFail={() => setMode("drawing")} />
      </Suspense>
    );
  return <AvatarDrawing state={state} className={className} />;
}
