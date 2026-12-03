import { QueryClient } from "@tanstack/react-query";
import { createBrowserHistory } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "@/app";
import { ecouterNavigationDuServiceWorker } from "@/lib/messages-sw";
import { createAppRouter } from "@/router";
import "./index.css";

const queryClient = new QueryClient();
const router = createAppRouter(createBrowserHistory());

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App router={router} queryClient={queryClient} />
  </StrictMode>,
);

// Le service worker n'existe qu'en production (le build l'émet) ; il porte le push.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  ecouterNavigationDuServiceWorker(router);
  void navigator.serviceWorker.register("/sw.js");
}
