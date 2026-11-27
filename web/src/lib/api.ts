import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { BotSettings, BotSnapshot, CopyPage, CopyReport, CopySettings, CopySettingsResponse, LiveSnapshot, M0112ModelResponse, M0112Page, M0112Wallet, Status, WalletPage } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try {
      msg = (await r.json()).detail ?? msg;
    } catch {
      /* not JSON */
    }
    throw new ApiError(r.status, msg);
  }
  if (!(r.headers.get("content-type") ?? "").includes("json")) {
    // the catch-all page route answered: this server process runs code from before the route existed
    throw new ApiError(r.status, "this server runs older code. Restart the tracker, or open the COPY-M0112 job's port (http://127.0.0.1:8781).");
  }
  return r.json() as Promise<T>;
}

export const api = {
  status: () => request<Status>("/api/status"),
  wallets: (query: string) => request<WalletPage>(`/api/wallets?${query}`),
  copy: (query: string) => request<CopyPage>(`/api/copy?${query}`),
  copyReport: (wallet: string) => request<CopyReport>(`/api/copy/${wallet}`),
  m0112: (query: string) => request<M0112Page>(`/api/m0112?${query}`),
  m0112Wallet: (wallet: string) => request<M0112Wallet>(`/api/m0112/${wallet}`),
  m0112Model: () => request<M0112ModelResponse>("/api/m0112-model"),
  live: () => request<LiveSnapshot>("/api/live"),
  bot: () => request<BotSnapshot>("/api/bot"),
  botPost: (path: string, body: unknown, method = "POST") =>
    request<unknown>(`/api/bot/${path}`, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  livePin: (wallet: string, pinned: boolean) =>
    request<{ pins: string[] }>("/api/live/pins", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ wallet, pinned }) }),
  copySettings: () => request<CopySettingsResponse>("/api/copy-settings"),
  saveCopySettings: (s: CopySettings) =>
    request<{ settings: CopySettings }>("/api/copy-settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(s) }),
};

export const useStatus = () => useQuery({ queryKey: ["status"], queryFn: api.status, refetchInterval: 10_000 });

/** One page of filtered wallets. Keeps the previous page on screen while the next loads, so the table doesn't flash. */
export const useWallets = (query: string) =>
  useQuery({ queryKey: ["wallets", query], queryFn: () => api.wallets(query), placeholderData: keepPreviousData, refetchInterval: 60_000 });

/** future.news profile page for a wallet. */
export const profileUrl = (wallet: string) => `https://future.news/address/${wallet}`;

export const useCopy = (query: string) =>
  useQuery({ queryKey: ["copy", query], queryFn: () => api.copy(query), placeholderData: keepPreviousData, refetchInterval: 30_000 });

export const useCopyReport = (wallet: string | null) =>
  useQuery({ queryKey: ["copy-report", wallet], queryFn: () => api.copyReport(wallet!), enabled: !!wallet });

export const useCopySettings = () => useQuery({ queryKey: ["copy-settings"], queryFn: api.copySettings });

export function useSaveCopySettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.saveCopySettings,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["copy-settings"] });
      qc.invalidateQueries({ queryKey: ["copy"] });
    },
  });
}

export const useM0112 = (query: string) =>
  useQuery({ queryKey: ["m0112", query], queryFn: () => api.m0112(query), placeholderData: keepPreviousData, refetchInterval: 30_000 });

export const useM0112Wallet = (wallet: string | null) =>
  useQuery({ queryKey: ["m0112-wallet", wallet], queryFn: () => api.m0112Wallet(wallet!), enabled: !!wallet });

export const useM0112Model = () => useQuery({ queryKey: ["m0112-model"], queryFn: api.m0112Model, refetchInterval: 30_000 });

export const useLive = () => useQuery({ queryKey: ["live"], queryFn: api.live, refetchInterval: 5_000 });

export function useLivePin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ wallet, pinned }: { wallet: string; pinned: boolean }) => api.livePin(wallet, pinned),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["live"] }),
  });
}

export const useBot = () => useQuery({ queryKey: ["bot"], queryFn: api.bot, refetchInterval: 3_000 });

/** kill / resume / reset / settings: every change refreshes the bot view */
export function useBotAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ path, body, method }: { path: "kill" | "resume" | "reset" | "settings"; body: unknown; method?: string }) => api.botPost(path, body, method),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["bot"] }),
  });
}

export type { BotSettings };
