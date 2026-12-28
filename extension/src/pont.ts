/** Le pont entre le panneau et la SPA qu'il affiche dans une iframe : les messages échangés par
 * `postMessage`. L'autre côté est `frontend/src/lib/pont.tsx` : à changer ensemble. */

export type MessageDeLaSpa =
  /** La SPA écoute : elle attend la Candidature de l'onglet. */
  | { type: "pret" }
  | { type: "ouvrir"; dossier: string; url: string }
  /** La Candidature est envoyée ou abandonnée. */
  | { type: "fermer"; dossier: string };

export type MessageDuPanneau =
  /** La Candidature liée à l'onglet affiché, s'il y en a une. */
  | { type: "onglet"; dossier: string | null }
  /** La réponse à `ouvrir` : `erreur` est `null` si l'onglet est devant. */
  | { type: "ouverture"; dossier: string; erreur: string | null };

/** Le message reçu, ou `null` s'il ne vient pas de la SPA (origine de l'app et cadre du panneau,
 * tous les deux) ou s'il est mal formé. */
export function lireMessage(
  evenement: MessageEvent,
  origineApp: string,
  spa: Window | null,
): MessageDeLaSpa | null {
  if (evenement.origin !== origineApp || spa === null || evenement.source !== spa) return null;
  const donnees = evenement.data as Record<string, unknown> | null;
  if (typeof donnees !== "object" || donnees === null) return null;
  const { type, dossier, url } = donnees;
  if (type === "pret") return { type };
  if (typeof dossier !== "string") return null;
  if (type === "fermer") return { type, dossier };
  if (type === "ouvrir" && typeof url === "string") return { type, dossier, url };
  return null;
}
