// Shared UI pieces: the copy-address button.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CopyButton } from "./ui";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("copy button", () => {
  it("copies the full address and says so", async () => {
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    render(<CopyButton text="0xabc" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy wallet address" }));
    await waitFor(() => expect(write).toHaveBeenCalledWith("0xabc"));
    expect(await screen.findByText("Copied")).toBeTruthy();
  });
});
