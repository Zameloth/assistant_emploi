import type { createAppRouter } from "@/router";
import { MESSAGE_NAVIGUER, routeInterne } from "@/sw-logic";

/** Repli du clic sur notification : le service worker demande à la page de naviguer elle-même. */
export function ecouterNavigationDuServiceWorker(
  router: ReturnType<typeof createAppRouter>,
  conteneur: EventTarget = navigator.serviceWorker,
) {
  conteneur.addEventListener("message", (evenement) => {
    const donnees = (evenement as MessageEvent).data as { type?: unknown; url?: unknown } | null;
    if (donnees?.type !== MESSAGE_NAVIGUER) return;
    const url = routeInterne(donnees.url);
    if (url !== donnees.url) return;
    router.history.push(url);
  });
}
