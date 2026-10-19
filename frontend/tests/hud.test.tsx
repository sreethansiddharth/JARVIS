import { render, screen } from "@testing-library/react";
import { HudModule, Telemetry, activityBuckets } from "../src/components/Hud";

const at = (msAgo: number, now: number) => ({ ts: new Date(now - msAgo).toISOString(), type: "x", message: "m", data: {} });

describe("HUD", () => {
  it("counts activity per 2-minute bucket over the last hour, ignoring older events", () => {
    const now = Date.parse("2026-10-19T12:00:00Z");
    const b = activityBuckets([at(10_000, now), at(20_000, now), at(5 * 60_000, now), at(2 * 3600_000, now)], now);
    expect(b).toHaveLength(30);
    expect(b[29]).toBe(2); // the last two minutes
    expect(b[27]).toBe(1); // 5 minutes ago
    expect(b.reduce((a, c) => a + c, 0)).toBe(3); // the 2-hour-old event is outside the window
  });

  it("describes the telemetry chart for screen readers", () => {
    const now = Date.now();
    render(<Telemetry entries={[at(1000, now), at(2000, now)]} />);
    expect(screen.getByRole("figure")).toHaveAccessibleName(/2 events in the last hour/);
  });

  it("shows the module code, tag and content", () => {
    render(
      <HudModule code="M-01 / Control" title="Approvals" tag="2 pending" tagTone="warn">
        <p>inside</p>
      </HudModule>,
    );
    expect(screen.getByText("M-01 / Control")).toBeInTheDocument();
    expect(screen.getByText("2 pending")).toHaveClass("text-warn");
    expect(screen.getByText("inside")).toBeInTheDocument();
  });
});
