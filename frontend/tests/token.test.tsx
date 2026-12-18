import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import App from "../src/App";
import { clearToken, getToken, setToken, verifyToken } from "../src/lib/api";
import Login from "../src/pages/Login";

afterEach(() => vi.unstubAllGlobals());

describe("token storage", () => {
  it("stores, trims and clears the token", () => {
    expect(getToken()).toBeNull();
    setToken("  abc123  ");
    expect(getToken()).toBe("abc123");
    expect(localStorage.getItem("jarvis_token")).toBe("abc123");
    clearToken();
    expect(getToken()).toBeNull();
    expect(localStorage.getItem("jarvis_token")).toBeNull();
  });

  it("verifyToken sends a bearer header and maps 401 to false", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}", { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    expect(await verifyToken(" bad ")).toBe(false);
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer bad");
    fetchMock.mockResolvedValue(new Response("{}", { status: 200 }));
    expect(await verifyToken("good")).toBe(true);
  });

  it("verifyToken surfaces the server's lockout message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Too many failed attempts. Try again in 15 minute(s)." }), { status: 429 })),
    );
    await expect(verifyToken("x")).rejects.toThrow(/Too many failed attempts/);
  });

  it("verifyToken reports an unreachable server instead of 'wrong token'", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("network")));
    await expect(verifyToken("x")).rejects.toThrow(/Cannot reach/);
  });
});

describe("Login", () => {
  it("rejects a wrong token and does not store it", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 401 })));
    const onLoggedIn = vi.fn();
    render(<Login onLoggedIn={onLoggedIn} />);
    await userEvent.type(screen.getByLabelText("Access token"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("not accepted");
    expect(getToken()).toBeNull();
    expect(onLoggedIn).not.toHaveBeenCalled();
  });

  it("stores a good token and signs in", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("{}", { status: 200 })));
    const onLoggedIn = vi.fn();
    render(<Login onLoggedIn={onLoggedIn} />);
    await userEvent.type(screen.getByLabelText("Access token"), "right");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(onLoggedIn).toHaveBeenCalled());
    expect(getToken()).toBe("right");
  });
});

describe("App auth state", () => {
  it("shows the login page without a token", () => {
    render(<App />);
    expect(screen.getByLabelText("Access token")).toBeInTheDocument();
  });

  it("a 401 anywhere clears the token and returns to login", async () => {
    setToken("stale");
    vi.stubGlobal("fetch", vi.fn().mockImplementation(async () => new Response("{}", { status: 200 })));
    vi.stubGlobal(
      "WebSocket",
      class {
        send() {}
        close() {}
      },
    );
    render(<App />);
    await screen.findAllByText("JARVIS");
    window.dispatchEvent(new Event("jarvis:unauthorized"));
    expect(await screen.findByLabelText("Access token")).toBeInTheDocument();
    expect(getToken()).toBeNull();
  });
});
