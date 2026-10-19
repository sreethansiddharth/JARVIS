import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import WhatsAppSettings from "../src/components/WhatsAppSettings";
import { api } from "../src/lib/api";

describe("WhatsApp settings", () => {
  afterEach(() => vi.restoreAllMocks());

  it("explains how to turn sending on when it is off", async () => {
    vi.spyOn(api, "whatsapp").mockResolvedValue({ enabled: false });
    render(<WhatsAppSettings />);
    expect(await screen.findByText(/JARVIS_WHATSAPP_SEND=true/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Link WhatsApp" })).toBeNull();
  });

  it("links: shows the QR code to scan, then the linked state", async () => {
    const st = vi.spyOn(api, "whatsapp")
      .mockResolvedValueOnce({ enabled: true, linked: false, linking: false, sent_today: 0, daily_cap: 30 })
      .mockResolvedValueOnce({ enabled: true, linked: false, linking: true, qr: "data:image/png;base64,AAAA", sent_today: 0, daily_cap: 30 })
      .mockResolvedValue({ enabled: true, linked: true, linking: false, linked_at: "2026-10-19T10:00:00Z", sent_today: 0, daily_cap: 30 });
    const link = vi.spyOn(api, "whatsappLink").mockResolvedValue({ enabled: true, linking: true });
    render(<WhatsAppSettings />);
    await userEvent.click(await screen.findByRole("button", { name: "Link WhatsApp" }));
    expect(link).toHaveBeenCalled();
    expect(await screen.findByAltText("WhatsApp QR code to scan")).toHaveAttribute("src", "data:image/png;base64,AAAA");
    await waitFor(() => expect(screen.getByTestId("wa-state")).toHaveTextContent(/Linked since/), { timeout: 4000 });
    expect(screen.getByRole("button", { name: "Unlink" })).toBeInTheDocument();
    expect(st).toHaveBeenCalled();
  });
});
