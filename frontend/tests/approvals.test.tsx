import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import ApprovalPanel, { canApprove } from "../src/components/ApprovalPanel";
import type { Approval } from "../src/lib/api";

const base: Approval = {
  id: "a1",
  created_at: "2026-01-01T00:00:00Z",
  expires_at: "2026-01-02T00:00:00Z",
  tool: "write_file",
  risk: "write",
  arguments: {},
  summary: "Create file `x`",
  paths: ["C:\\ws\\p\\x.txt"],
  preview: "hello",
  tier: 1,
  mode: "batch",
  project: "p",
  status: "pending",
  result: null,
  requires_confirmation: false,
  confirm_target: null,
};
const dangerous: Approval = {
  ...base,
  id: "d1",
  tool: "delete_path",
  risk: "dangerous",
  summary: "DELETE file `victim.txt`",
  tier: 3,
  mode: "safe",
  requires_confirmation: true,
  confirm_target: "victim.txt",
};

function renderPanel(approvals: Approval[], handlers: Partial<Parameters<typeof ApprovalPanel>[0]> = {}) {
  const props = {
    approvals,
    busy: new Set<string>(),
    error: null,
    onApprove: vi.fn(),
    onReject: vi.fn(),
    onApproveBatch: vi.fn(),
    ...handlers,
  };
  render(<ApprovalPanel {...props} />);
  return props;
}

describe("canApprove", () => {
  it("is always true for normal actions", () => {
    expect(canApprove(base, "")).toBe(true);
  });
  it("requires the exact name for dangerous actions", () => {
    expect(canApprove(dangerous, "")).toBe(false);
    expect(canApprove(dangerous, "victim")).toBe(false);
    expect(canApprove(dangerous, "Victim.txt")).toBe(false);
    expect(canApprove(dangerous, "victim.txt ")).toBe(false);
    expect(canApprove(dangerous, "victim.txt")).toBe(true);
  });
  it("fails closed when the target is missing", () => {
    expect(canApprove({ requires_confirmation: true, confirm_target: null }, "")).toBe(false);
  });
});

describe("ApprovalPanel", () => {
  it("shows summary, path and preview", () => {
    renderPanel([base]);
    expect(screen.getByText("Create file `x`")).toBeInTheDocument();
    expect(screen.getByText("C:\\ws\\p\\x.txt")).toBeInTheDocument();
    expect(screen.getByLabelText("Preview")).toHaveTextContent("hello");
  });

  it("keeps Approve disabled for a dangerous action until the exact name is typed", async () => {
    const user = userEvent.setup();
    const p = renderPanel([dangerous]);
    const approve = screen.getByRole("button", { name: "Approve" });
    const input = screen.getByLabelText("Type the name to confirm");
    expect(approve).toBeDisabled();
    await user.type(input, "victim");
    expect(approve).toBeDisabled();
    await user.type(input, ".txt");
    expect(approve).toBeEnabled();
    await user.click(approve);
    expect(p.onApprove).toHaveBeenCalledWith("d1", "victim.txt");
    await user.clear(input);
    expect(approve).toBeDisabled();
  });

  it("enables Approve immediately for normal actions and calls the handlers", async () => {
    const user = userEvent.setup();
    const p = renderPanel([base]);
    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(p.onApprove).toHaveBeenCalledWith("a1", undefined);
    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(p.onReject).toHaveBeenCalledWith("a1");
  });

  it("disables both buttons while a decision is in flight", () => {
    renderPanel([base], { busy: new Set(["a1"]) });
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Working..." })).toBeDisabled();
  });

  it("offers one batch approval only for 2+ batch actions in the same project", async () => {
    const user = userEvent.setup();
    const p = renderPanel([base, { ...base, id: "a2" }, { ...base, id: "a3", project: "other" }, dangerous]);
    const btn = screen.getByRole("button", { name: /Approve all 2 actions in "p"/ });
    await user.click(btn);
    expect(p.onApproveBatch).toHaveBeenCalledWith(["a1", "a2"]);
    expect(screen.queryByRole("button", { name: /in "other"/ })).toBeNull();
  });

  it("shows an empty state and errors", () => {
    renderPanel([], { error: "boom" });
    expect(screen.getByText("Nothing is waiting for approval.")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("boom");
  });

  it("gives Approve and Reject at least 48px of height", () => {
    renderPanel([base]);
    for (const name of ["Approve", "Reject"]) {
      expect(screen.getByRole("button", { name }).className).toContain("min-h-12"); // 3rem = 48px
    }
  });
});
