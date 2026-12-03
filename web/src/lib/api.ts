// The web API client: one function per route, React Query hooks around them, and the auth event that locks the app on a 401.
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type {
  Candidate,
  CandidatesPage,
  AccountResponse, AccountSettings, AuthState, BandVerdictsPage, BotName, BracketsOverall, BracketsWallet, BotSettings, BotSnapshot, BotsSummary, CopyPage, CopyReport, CopySettings, CopySettingsResponse, CopyWeights, ClosedPeriod, LivePositions, WalletSummary,
  Health, M0112ModelResponse, M0112Page, M0112Wallet, RecommendedPage, Status, User, WalletPage,
} from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string, public auth?: string) {
    super(message);
  }
}

/** Fired when the server says the session is gone or locked; the auth gate listens and shows the right screen. */
export const AUTH_EVENT = "wallet-tracker:auth";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { credentials: "same-origin", ...init });
  if (!r.ok) {
    let msg = r.statusText;
    let auth: string | undefined;
    try {
      const j = await r.json();
      msg = j.detail ?? msg;
      auth = j.auth;
    } catch {
      /* not JSON */
    }
    if (r.status === 401 && auth) window.dispatchEvent(new CustomEvent(AUTH_EVENT, { detail: auth }));
    throw new ApiError(r.status, msg, auth);
  }
  if (!(r.headers.get("content-type") ?? "").includes("json")) {
    // the catch-all page route answered: this server process runs code from before the route existed
    throw new ApiError(r.status, "this server runs older code. Restart it to load the new version.");
  }
  return r.json() as Promise<T>;
}

const json = (method: string, body?: unknown): RequestInit => ({ method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });

export const api = {
  status: () => request<Status>("/api/status"),
  health: () => request<Health>("/api/health"),
  wallets: (query: string) => request<WalletPage>(`/api/wallets?${query}`),
  copy: (query: string) => request<CopyPage>(`/api/copy?${query}`),
  copyReport: (wallet: string) => request<CopyReport>(`/api/copy/${wallet}`),
  m0112: (query: string) => request<M0112Page>(`/api/m0112?${query}`),
  m0112Wallet: (wallet: string) => request<M0112Wallet>(`/api/m0112/${wallet}`),
  m0112Model: () => request<M0112ModelResponse>("/api/m0112-model"),
  bots: () => request<BotsSummary>("/api/bots"),
  bot: (name: BotName) => request<BotSnapshot>(`/api/bot/${name}`),
  recommended: (name: BotName) => request<RecommendedPage>(`/api/bot/${name}/recommended`),
  botPost: (path: string, body: unknown, method = "POST") => request<unknown>(`/api/bot/${path}`, json(method, body)),
  brackets: (wallet: string) => request<BracketsWallet>(`/api/brackets/${wallet}`),
  bracketsOverall: () => request<BracketsOverall>("/api/brackets-overall"),
  bandVerdicts: (q: BandVerdictsQuery) => request<BandVerdictsPage>(`/api/band-verdicts?${new URLSearchParams(Object.entries(q).map(([k, v]) => [k, String(v)]))}`),
  candidates: (q: string) => request<CandidatesPage>(`/api/candidates?${q}`),
  candidate: (w: string) => request<Candidate>(`/api/candidates/${w}`),
  copyWeights: () => request<CopyWeights>("/api/copy-weights"),
  walletSummary: (w: string) => request<WalletSummary>(`/api/wallet/${w}/summary`),
  walletPositions: (w: string) => request<LivePositions>(`/api/wallet/${w}/positions`),
  walletClosed: (w: string, period: ClosedPeriod) => request<LivePositions>(`/api/wallet/${w}/closed?period=${period}`),
  copySettings: () => request<CopySettingsResponse>("/api/copy-settings"),
  saveCopySettings: (s: CopySettings) => request<{ settings: CopySettings }>("/api/copy-settings", json("PUT", s)),
  // sign-in
  authState: () => request<AuthState>("/api/auth/state"),
  signup: (b: { email: string; name: string; password: string; settings: Partial<AccountSettings> }) => request<AuthState>("/api/auth/signup", json("POST", b)),
  login: (b: { email: string; password: string }) => request<AuthState>("/api/auth/login", json("POST", b)),
  logout: () => request<AuthState>("/api/auth/logout", json("POST")),
  lock: () => request<AuthState>("/api/auth/lock", json("POST")),
  unlock: (password: string) => request<AuthState>("/api/auth/unlock", json("POST", { password })),
  ping: () => request<AuthState>("/api/auth/ping", json("POST")),
  account: () => request<AccountResponse>("/api/account"),
  saveAccount: (b: { name?: string; email?: string; settings?: Partial<AccountSettings> }) => request<{ user: User }>("/api/account", json("PUT", b)),
  changePassword: (old: string, next: string) => request<{ ok: boolean }>("/api/account/password", json("PUT", { old, new: next })),
};

export const useStatus = () => useQuery({ queryKey: ["status"], queryFn: api.status, refetchInterval: 10_000 });
export const useHealth = () => useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 30_000 });

/** One page of filtered wallets. Keeps the previous page on screen while the next loads, so the table doesn't flash. */
export const useWallets = (query: string) =>
  useQuery({ queryKey: ["wallets", query], queryFn: () => api.wallets(query), placeholderData: keepPreviousData, refetchInterval: 60_000 });

/** future.news profile page for a wallet. */
export const profileUrl = (wallet: string) => `https://future.news/address/${wallet}`;

export const useCopy = (query: string) =>
  useQuery({ queryKey: ["copy", query], queryFn: () => api.copy(query), placeholderData: keepPreviousData, refetchInterval: 30_000 });

/** The 33-check copy replay of one wallet; a wallet the tracker never checked answers 404 (not an error to retry). */
export const useCopyReport = (wallet: string | null) =>
  useQuery({ queryKey: ["copy-report", wallet], queryFn: () => api.copyReport(wallet!), enabled: !!wallet, retry: false });

export const useCopySettings = () => useQuery({ queryKey: ["copy-settings"], queryFn: api.copySettings });

export function useSaveCopySettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.saveCopySettings,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["copy-settings"] });
      qc.invalidateQueries({ queryKey: ["copy"] });
      qc.invalidateQueries({ queryKey: ["m0112"] });
    },
  });
}

export const useM0112 = (query: string) =>
  useQuery({ queryKey: ["m0112", query], queryFn: () => api.m0112(query), placeholderData: keepPreviousData, refetchInterval: 30_000 });

export const useM0112Wallet = (wallet: string | null) =>
  useQuery({ queryKey: ["m0112-wallet", wallet], queryFn: () => api.m0112Wallet(wallet!), enabled: !!wallet });

export const useM0112Model = () => useQuery({ queryKey: ["m0112-model"], queryFn: api.m0112Model, refetchInterval: 30_000 });

export const useBrackets = (wallet: string | null) =>
  useQuery({ queryKey: ["brackets", wallet], queryFn: () => api.brackets(wallet!), enabled: !!wallet, retry: false });
export interface BandVerdictsQuery {
  win: string;
  scope: "shortlist" | "all";
  sort: string;
  desc: boolean;
  q: string;
  limit: number;
  offset: number;
}
export const useBandVerdicts = (q: BandVerdictsQuery) =>
  useQuery({ queryKey: ["band-verdicts", q], queryFn: () => api.bandVerdicts(q), retry: false, placeholderData: keepPreviousData });
export const useCandidates = (q: string) =>
  useQuery({ queryKey: ["candidates", q], queryFn: () => api.candidates(q), retry: false, placeholderData: keepPreviousData });
/** The weighted copy score's weights; refitted rarely, so cached for 10 minutes. */
export const useCopyWeights = () => useQuery({ queryKey: ["copy-weights"], queryFn: api.copyWeights, retry: false, staleTime: 600_000 });
export const useCandidate = (w: string | null) =>
  useQuery({ queryKey: ["candidate", w], queryFn: () => api.candidate(w!), enabled: !!w, retry: false });
/** The wallet tab, live from Polymarket (the server caches each answer for a minute). */
export const useWalletSummary = (w: string | null) =>
  useQuery({ queryKey: ["wallet-summary", w], queryFn: () => api.walletSummary(w!), enabled: !!w, retry: false, staleTime: 60_000 });
export const useWalletPositions = (w: string | null) =>
  useQuery({ queryKey: ["wallet-positions", w], queryFn: () => api.walletPositions(w!), enabled: !!w, retry: false, staleTime: 60_000 });
export const useWalletClosed = (w: string | null, period: ClosedPeriod) =>
  useQuery({ queryKey: ["wallet-closed", w, period], queryFn: () => api.walletClosed(w!, period), enabled: !!w, retry: false, staleTime: 60_000 });
export const useBracketsOverall = (enabled: boolean) =>
  useQuery({ queryKey: ["brackets-overall"], queryFn: api.bracketsOverall, enabled, retry: false, staleTime: 300_000 });

export const useBots = () => useQuery({ queryKey: ["bots"], queryFn: api.bots, refetchInterval: 5_000 });
export const useBot = (name: BotName) => useQuery({ queryKey: ["bot", name], queryFn: () => api.bot(name), refetchInterval: 3_000 });
export const useRecommended = (name: BotName) => useQuery({ queryKey: ["recommended", name], queryFn: () => api.recommended(name), refetchInterval: 60_000 });

/** kill (every bot) / list / resume / reset / settings (one bot): every change refreshes the bot views */
export function useBotAction(name: BotName) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ path, body, method }: { path: "kill" | "list" | "resume" | "reset" | "settings"; body: unknown; method?: string }) =>
      api.botPost(path === "kill" ? "kill" : `${name}/${path}`, body, method),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["bot"] });
      qc.invalidateQueries({ queryKey: ["bots"] });
      qc.invalidateQueries({ queryKey: ["recommended"] });
    },
  });
}

// ---- sign-in and account

export const useAuth = () => useQuery({ queryKey: ["auth"], queryFn: api.authState, refetchInterval: 60_000, retry: false, refetchOnWindowFocus: true });

/** sign-up / sign-in / unlock / lock / sign-out: each answers with the new auth state, which replaces the cached one */
export function useAuthAction<A>(fn: (a: A) => Promise<AuthState>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (st) => {
      qc.setQueryData(["auth"], st);
      if (st.state === "active") qc.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "auth" });
      else if (st.state !== "locked") qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "auth" }); // signed out: drop cached data
    },
  });
}

export const useAccount = () => useQuery({ queryKey: ["account"], queryFn: api.account, refetchInterval: 30_000 });

export function useSaveAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: api.saveAccount,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["account"] });
      qc.invalidateQueries({ queryKey: ["auth"] });
      qc.invalidateQueries({ queryKey: ["bots"] });
    },
  });
}

export const useChangePassword = () => useMutation({ mutationFn: ({ old, next }: { old: string; next: string }) => api.changePassword(old, next) });

export type { BotSettings };
