import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { api, setToken, type StudyDocument } from "../src/lib/api";
import Study from "../src/pages/Study";

const doc = (over: Partial<StudyDocument> = {}): StudyDocument => ({
  id: "d1", name: "Politics.pdf", path: "C:\\books\\Politics.pdf", toc_source: "pdf", pages: 320, leaves: 41,
  added_at: "2026-11-01T10:00:00Z", ...over,
});

beforeEach(() => setToken("t"));
afterEach(() => vi.restoreAllMocks());

it("lists documents with their ToC source and shows an answer with its cited section", async () => {
  vi.spyOn(api, "studyDocuments").mockResolvedValue({ documents: [doc(), doc({ id: "d2", name: "OS slides.pdf", toc_source: "generated" })] });
  vi.spyOn(api, "studyAsk").mockResolvedValue({
    found: true, answer: "Seats follow votes.\n\n*From 4.2.3 Electoral Systems & Political Parties, p.103-104.*", spoken: "",
    citation: "From 4.2.3 Electoral Systems & Political Parties, p.103-104.",
    sections: [{ section_id: "d1-012", doc_name: "Politics.pdf", path: "Ch 4 > 4.2 > 4.2.3 Electoral Systems & Political Parties", pages: "p.103-104" }],
  });
  render(<Study onBack={() => {}} onLogout={() => {}} />);
  expect(await screen.findByText("PDF table of contents")).toBeInTheDocument();
  expect(screen.getByText("Generated ToC")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Question"), "why many parties?");
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
  expect(await screen.findByText(/Seats follow votes/)).toBeInTheDocument();
  expect(screen.getByText("p.103-104")).toBeInTheDocument();
  expect(screen.getByText(/Ch 4 > 4.2 > 4.2.3/)).toBeInTheDocument();
});

it("upload and removal both wait for approval", async () => {
  vi.spyOn(api, "studyDocuments").mockResolvedValue({ documents: [doc()] });
  const up = vi.spyOn(api, "studyUpload").mockResolvedValue({ uploaded: "upload:x.pdf", action_id: "a1", summary: "Add 'x.pdf' as a study document" });
  const del = vi.spyOn(api, "studyDelete").mockResolvedValue({ action_id: "a2", summary: "Remove" });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  render(<Study onBack={() => {}} onLogout={() => {}} />);
  await screen.findByText("Politics.pdf");
  await userEvent.upload(screen.getByLabelText("PDF file"), new File(["%PDF-1.7"], "x.pdf", { type: "application/pdf" }));
  await waitFor(() => expect(up).toHaveBeenCalled());
  expect(await screen.findByText(/Approve "Add 'x.pdf' as a study document"/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: "Remove…" }));
  expect(del).toHaveBeenCalledWith("d1");
  expect(await screen.findByText(/waiting for your approval/)).toBeInTheDocument();
});
