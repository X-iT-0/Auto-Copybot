// The auth gate: sign-up steps, sign-in errors, unlock, and locking after inactivity or when the API says so.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AUTH_EVENT } from "../../lib/api";
import { initials } from "../../lib/format";
import AuthGate from "./AuthGate";
import { strength } from "./Fields";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const user = { id: 1, email: "me@example.com", name: "Ada Lovelace", created_at: 0, settings: { lock_minutes: 30, polymarket_address: null } };
const json = (x: unknown, status = 200) => new Response(JSON.stringify(x), { status, headers: { "Content-Type": "application/json" } });
const st = (state: string, extra: object = {}) => ({ has_account: state !== "none", state, user: state === "none" || state === "signed_out" ? null : user, lock_s: 1800, idle_s: 0, ...extra });

function mount(states: unknown[], answers: Record<string, unknown> = {}) {
  let i = 0;
  const f = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const u = String(input);
    if (u === "/api/auth/state") return json(states[Math.min(i++, states.length - 1)]);
    if (u in answers) return answers[u] instanceof Response ? (answers[u] as Response) : json(answers[u]);
    return json(st("active"));
  });
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthGate><p>the app</p></AuthGate>
    </QueryClientProvider>,
  );
  return f;
}
const body = (f: ReturnType<typeof mount>, url: string) => JSON.parse(String(f.mock.calls.find((c) => String(c[0]) === url)![1]!.body));

describe("auth gate", () => {
  it("creates the first account in three steps", async () => {
    const f = mount([st("none")], { "/api/auth/signup": st("active") });
    expect(await screen.findByText("Create your account")).toBeTruthy();
    const next = screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "me@example.com" } });
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "Correct horse 9!" } });
    expect(screen.getByText("Strong")).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/^Confirm password/), { target: { value: "Correct horse" } });
    expect(screen.getByText("The passwords don't match.")).toBeTruthy();
    expect(next.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText(/^Confirm password/), { target: { value: "Correct horse 9!" } });
    fireEvent.click(next);
    fireEvent.change(await screen.findByLabelText("Display name"), { target: { value: "Ada Lovelace" } });
    fireEvent.change(screen.getByLabelText("Polymarket address (optional)"), { target: { value: "0x12" } });
    expect((screen.getByRole("button", { name: "Continue" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Polymarket address (optional)"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByLabelText("Auto-lock after")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("the app")).toBeTruthy();
    expect(body(f, "/api/auth/signup")).toEqual({ email: "me@example.com", name: "Ada Lovelace", password: "Correct horse 9!", settings: { lock_minutes: 30, polymarket_address: null } });
  });

  it("signs in, and shows the server's message on a wrong password", async () => {
    const f = mount([st("signed_out")], { "/api/auth/login": json({ detail: "wrong email or password" }, 401) });
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "me@example.com" } });
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "nope" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("wrong email or password")).toBeTruthy();
    expect(body(f, "/api/auth/login")).toEqual({ email: "me@example.com", password: "nope" });
    expect(screen.queryByText("the app")).toBeNull();
  });

  it("unlocks a locked session with the password", async () => {
    const f = mount([st("locked")], { "/api/auth/unlock": st("active") });
    expect(await screen.findByText("Locked")).toBeTruthy();
    expect(screen.getByText(/Locked after 30 minutes without activity/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: "Correct horse 9!" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }));
    expect(await screen.findByText("the app")).toBeTruthy();
    expect(body(f, "/api/auth/unlock")).toEqual({ password: "Correct horse 9!" });
  });

  it("locks itself after the idle time, and when any API call says the session is locked", async () => {
    const f = mount([st("active", { lock_s: 1 }), st("locked")], { "/api/auth/lock": st("locked") });
    expect(await screen.findByText("the app")).toBeTruthy();
    await waitFor(() => expect(f.mock.calls.some((c) => String(c[0]) === "/api/auth/lock")).toBe(true), { timeout: 3000 });
    expect(await screen.findByText("Locked")).toBeTruthy();
    cleanup();
    mount([st("active"), st("locked")]);
    expect(await screen.findByText("the app")).toBeTruthy();
    window.dispatchEvent(new CustomEvent(AUTH_EVENT, { detail: "locked" }));
    expect(await screen.findByText("Locked")).toBeTruthy();
  });

  it("helpers: initials and password strength", () => {
    expect(initials("Ada Lovelace")).toBe("AL");
    expect(initials("  ada ")).toBe("A");
    expect(strength("short")).toBe(0);
    expect(strength("longenough")).toBe(1);
    expect(strength("Long Enough Pass1!")).toBe(4);
  });
});
