/** Logique du service worker, sans API du navigateur pour être testable (le branchement est dans `sw.ts`). */

export interface ClientFenetre {
  url: string;
  visibilityState?: string;
  focused?: boolean;
  focus(): Promise<unknown>;
  /** Absent ou refusé selon le navigateur : voir le repli par `postMessage`. */
  navigate?(url: string): Promise<unknown>;
  postMessage(message: unknown): void;
}

/** Message envoyé à l'application pour qu'elle navigue elle-même (écouteur : `lib/messages-sw.ts`). */
export const MESSAGE_NAVIGUER = "naviguer";

const TITRE_PAR_DEFAUT = "Assistant emploi";

/** Une route de l'application seulement (chemin absolu, pas `//hote`) : jamais une URL extérieure. */
export function routeInterne(url: unknown): string {
  return typeof url === "string" && /^\/(?!\/)/.test(url) ? url : "/";
}

/** Traduit la charge du push (`{titre, corps, url}`, voir `PushWebPush`) en notification. */
export function notificationDuPush(charge: string | null) {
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

/** La fenêtre au premier plan si l'on peut la reconnaître, sinon la première. */
function fenetreCible(fenetres: readonly ClientFenetre[]): ClientFenetre | undefined {
  return (
    fenetres.find((f) => f.focused) ??
    fenetres.find((f) => f.visibilityState === "visible") ??
    fenetres[0]
  );
}

/**
 * Au clic : la PWA déjà ouverte passe au premier plan (`focus` d'abord, il exige l'activation du
 * clic) puis va à la route ; sans `navigate`, l'application navigue elle-même sur message. Une
 * fenêtre ne s'ouvre que s'il n'y en a aucune : jamais en double.
 */
export async function clicSurNotification(
  url: string,
  fenetres: readonly ClientFenetre[],
  ouvrir: (url: string) => Promise<unknown> | unknown,
): Promise<void> {
  const cible = fenetreCible(fenetres);
  if (!cible) {
    await ouvrir(url);
    return;
  }
  try {
    await cible.focus();
  } catch {
    // Refusé hors activation : on navigue quand même.
  }
  try {
    if (!cible.navigate) throw new Error("navigate indisponible");
    await cible.navigate(url);
  } catch {
    cible.postMessage({ type: MESSAGE_NAVIGUER, url });
  }
}
