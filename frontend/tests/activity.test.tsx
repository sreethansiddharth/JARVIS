import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ActivityLog, { filterEntries } from "../src/components/ActivityLog";
import type { ActivityEntry } from "../src/lib/api";

const e = (type: string, message: string): ActivityEntry => ({ ts: "2026-01-01T10:00:00Z", type, message, data: {} });
const entries = [
  e("action_failed", "Failed: one"),
  e("action_executed", "Executed: two"),
  e("action_approved", "Approved: two"),
  e("action_proposed", "Proposed: two"),
  e("startup", "JARVIS started"),
];

describe("ActivityLog", () => {
  it("filters by type", () => {
    expect(filterEntries(entries, "all")).toHaveLength(5);
    expect(filterEntries(entries, "failed").map((x) => x.message)).toEqual(["Failed: one"]);
    expect(filterEntries(entries, "proposed")).toHaveLength(1);
  });

  it("keeps API order (newest first) and filters via the chips", async () => {
    render(<ActivityLog entries={entries} />);
    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Failed: one");
    await userEvent.click(screen.getByRole("button", { name: "executed" }));
    expect(within(screen.getByRole("list")).getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "executed" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "rejected" }));
    expect(screen.getByText("No activity yet.")).toBeInTheDocument();
  });
});
