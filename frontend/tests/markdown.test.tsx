import { render, screen } from "@testing-library/react";
import Markdown from "../src/lib/markdown";
import ChatPanel from "../src/components/ChatPanel";

describe("Markdown in chat replies", () => {
  it("renders headings, bold, italics, code and lists instead of raw symbols", () => {
    const { container } = render(
      <Markdown text={"#### Bottom Line\n\nBMW's rise is **technical mastery** and *reinvention*.\n\n- one\n- `two`\n\n1. first\n2. second"} />,
    );
    expect(screen.getByRole("heading", { level: 4 })).toHaveTextContent("Bottom Line");
    expect(container.textContent).not.toMatch(/[#*`]/);
    expect(container.querySelector("strong")).toHaveTextContent("technical mastery");
    expect(container.querySelector("em")).toHaveTextContent("reinvention");
    expect(container.querySelectorAll("ul li")).toHaveLength(2);
    expect(container.querySelectorAll("ol li")).toHaveLength(2);
    expect(container.querySelector("code")).toHaveTextContent("two");
  });

  it("renders tables and fenced code", () => {
    const { container } = render(<Markdown text={"| Model | Year |\n|---|---|\n| M3 | 1986 |\n\n```\nx = 1\n```"} />);
    expect(container.querySelectorAll("th")).toHaveLength(2);
    expect(container.querySelector("td")).toHaveTextContent("M3");
    expect(container.querySelector("pre")).toHaveTextContent("x = 1");
  });

  it("never creates HTML from text and drops unsafe link schemes", () => {
    const { container } = render(
      <Markdown text={'<img src=x onerror="alert(1)"> [click](javascript:alert(1)) [ok](https://example.com)'} />,
    );
    expect(container.querySelector("img")).toBeNull();
    const links = container.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0]).toHaveAttribute("href", "https://example.com");
    expect(links[0]).toHaveAttribute("rel", "noopener noreferrer");
    expect(container.textContent).toContain("click");
  });

  it("shows message drafts as an open-in-app button", () => {
    render(<Markdown text={"Draft ready.\n\n[Open in WhatsApp: +918096780999](https://wa.me/918096780999?text=Hi%20amma)"} />);
    const a = screen.getByRole("link", { name: "Open in WhatsApp: +918096780999" });
    expect(a).toHaveAttribute("href", "https://wa.me/918096780999?text=Hi%20amma");
    expect(a).toHaveAttribute("target", "_blank");
  });

  it("formats JARVIS replies but keeps the user's own text literal", () => {
    render(
      <ChatPanel
        loading={false}
        error={null}
        onSend={() => {}}
        messages={[
          { role: "user", content: "**not bold**", created_at: "" },
          { role: "assistant", content: "**bold**", created_at: "" },
        ]}
      />,
    );
    expect(screen.getByText("**not bold**")).toBeInTheDocument();
    expect(screen.getByText("bold").tagName).toBe("STRONG");
  });
});
