/** Logique du service worker, sans API du navigateur pour être testable (le branchement est dans `sw.ts`). */

export interface ClientFenetre {
  url: string;
  focus(): Promise<unknown>;
  navigate(url: string): Promise<unknown>;
}

const TITRE_PAR_DEFAUT = "Assistant emploi";

/** Une route de l'application seulement (chemin absolu, pas `//hote`) : jamais une URL extérieure. */
function routeInterne(url: unknown): string {
  return typeof url === "string" && /^\/(?!\/)/.test(url) ? url : "/";
}

/** Traduit la charge du push (`{titre, corps, url}`, voir `PushWebPush`) en notification. */
export function afficherNotification(charge: string | null) {
  let donnees: { titre?: unknown; corps?: unknown; url?: unknown } = {};
  try {
    donnees = charge ? JSON.parse(charge) : {};
  } catch {
    // Charge illisible : notification générique plutôt que rien (iOS exige d'en afficher une).
  }
  return {
    titre: typeof donnees.titre === "string" ? donnees.titre : TITRE_PAR_DEFAUT,
    options: {
      body: typeof donnees.corps === "string" ? donnees.corps : "",
      data: { url: routeInterne(donnees.url) },
      icon: "/icons/icon-192.png",
    },
  };
}

/** Au clic : la PWA déjà ouverte passe au premier plan sur la route, sinon une fenêtre s'ouvre. */
export async function clicSurNotification(
  url: string,
  fenetres: readonly ClientFenetre[],
  ouvrir: (url: string) => Promise<unknown> | unknown,
): Promise<void> {
  const ouverte = fenetres[0];
  if (!ouverte) {
    await ouvrir(url);
    return;
  }
  try {
    await ouverte.navigate(url);
    await ouverte.focus();
  } catch {
    // `navigate` est refusé hors du contrôle du worker : une nouvelle fenêtre vaut mieux que rien.
    await ouvrir(url);
  }
}
