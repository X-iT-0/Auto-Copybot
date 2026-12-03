// Entry point: the query client, the router, and every page behind the sign-in (AuthGate).
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import Layout from "./components/Layout";
import AuthGate from "./components/auth/AuthGate";
import Account from "./pages/Account";
import Bot from "./pages/Bot";
import CopyWallets from "./pages/CopyWallets";
import Wallets from "./pages/Wallets";
import Brackets from "./pages/Brackets";
import Bands from "./pages/Bands";
import StatusPage from "./pages/Status";
import "@fontsource-variable/inter";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/600.css";
import "./styles/tokens.css";
import "./styles/app.css";
import "./styles/lists.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 10_000, retry: 1, refetchOnWindowFocus: true } },
});

/** Old bookmarks: /m0112 is now the home page (same query string), /live is gone. */
function Moved({ to }: { to: string }) {
  const { search } = useLocation();
  return <Navigate to={`${to}${search}`} replace />;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthGate>
          <Routes>
            <Route element={<Layout />}>
              <Route index element={<CopyWallets />} />
              <Route path="bot" element={<Bot />} />
              <Route path="wallets" element={<Wallets />} />
              <Route path="brackets" element={<Brackets />} />
              <Route path="bands" element={<Bands />} />
              <Route path="account" element={<Account />} />
              <Route path="status" element={<StatusPage />} />
              <Route path="m0112" element={<Moved to="/" />} />
              <Route path="live" element={<Moved to="/bot" />} />
              <Route path="*" element={<main className="main"><p className="muted">Page not found.</p></main>} />
            </Route>
          </Routes>
        </AuthGate>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
