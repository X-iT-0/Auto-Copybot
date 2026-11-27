import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};

export default defineConfig({
  plugins: [react()],
  // In development the API runs separately: python -m wallet_tracker serve (port 8780).
  server: { proxy: { "/api": env.TRACKER_API ?? "http://127.0.0.1:8780" } },
  build: { target: "es2022" },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
});
