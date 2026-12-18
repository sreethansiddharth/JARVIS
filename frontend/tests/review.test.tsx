import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ChatPanel from "../src/components/ChatPanel";
import type { ChatMessage } from "../src/lib/api";

const base = { thinker: "openai/gpt-oss-120b", verifier: "qwen/qwen3.8-27b", finalizer: "openai/gpt-oss-20b" };

it("shows which model checked a reply and what it fixed", async () => {
  const messages: ChatMessage[] = [
    { role: "user", content: "what is 17*23?" },
    {
      role: "assistant",
      content: "17 times 23 is 391, sir.",
      review: { ...base, status: "fixed", verdict: "wrong", issues: [{ problem: "17*23 is 391, not 381", fix: "say 391" }] },
    },
    { role: "assistant", content: "Mergesort is O(n log n).", review: { ...base, status: "verified", verdict: "correct", issues: [] } },
    { role: "assistant", content: "Hello.", review: { ...base, status: "unchecked", reason: "the verifier was unavailable" } },
    { role: "assistant", content: "No review here." },
  ];
  render(<ChatPanel messages={messages} loading={false} error={null} onSend={() => {}} />);
  const fixed = screen.getByText("✓ Checked by qwen3.8-27b: 1 fix applied");
  await userEvent.click(fixed);
  expect(screen.getByText("17*23 is 391, not 381 → say 391")).toBeInTheDocument();
  expect(screen.getByText(/Drafted by gpt-oss-120b, checked by qwen3.8-27b, final answer by gpt-oss-20b/)).toBeInTheDocument();
  expect(screen.getByText("✓ Checked by qwen3.8-27b")).toBeInTheDocument();
  expect(screen.getByText("Not double-checked (the verifier was unavailable).")).toBeInTheDocument();
  expect(screen.getAllByText(/Checked by|Not double-checked/)).toHaveLength(3);
});
