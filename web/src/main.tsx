import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import CopyTargets from "./pages/CopyTargets";
import Bot from "./pages/Bot";
import Live from "./pages/Live";
import M0112 from "./pages/M0112";
import Wallets from "./pages/Wallets";
import "@fontsource-variable/inter";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/600.css";
import "./styles/tokens.css";
import "./styles/app.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 10_000, retry: 1, refetchOnWindowFocus: true } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<CopyTargets />} />
            <Route path="m0112" element={<M0112 />} />
            <Route path="live" element={<Live />} />
            <Route path="bot" element={<Bot />} />
            <Route path="wallets" element={<Wallets />} />
            <Route path="*" element={<main className="main"><p className="muted">Page not found.</p></main>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
