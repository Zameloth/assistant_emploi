/** Le pont entre le panneau et la SPA qu'il affiche dans une iframe : les messages échangés par
 * `postMessage`. L'autre côté est `frontend/src/lib/pont.tsx` : à changer ensemble. */

import type { Instantane, Lecture, OffreLue } from "./lecture";
import type { EtatDeChamp, Inventaire, Plan } from "./remplissage";

export type MessageDeLaSpa =
  /** La SPA écoute : elle attend la Candidature de l'onglet. */
  | { type: "pret" }
  | { type: "ouvrir"; dossier: string; url: string }
  /** La Candidature est envoyée ou abandonnée. */
  | { type: "fermer"; dossier: string }
  /** « Lire cette page » et « Enregistrer cette page », sur l'onglet de la Candidature. */
  | { type: "lire"; dossier: string }
  | { type: "enregistrer"; dossier: string }
  /** « Pré-remplir », sur l'onglet de la Candidature, en trois temps : l'inventaire du formulaire,
   * puis le plan de l'app (une fois pour les fichiers, une fois pour les textes), enfin les
   * contours, sans réponse. */
  | { type: "inventorier"; dossier: string }
  | { type: "remplir"; dossier: string; plan: Plan }
  | { type: "marquer"; dossier: string; etats: EtatDeChamp[] }
  /** « Lire cette Offre », sur l'onglet affiché, qui doit être encore à `url`. */
  | { type: "lire_offre"; url: string };

export type MessageDuPanneau =
  /** La Candidature liée à l'onglet affiché, s'il y en a une. */
  | { type: "onglet"; dossier: string | null }
  /** L'adresse de l'onglet affiché, à chaque changement : l'app dit s'il y a une Offre à lire.
   * `null` si ce n'est pas une page web. */
  | { type: "page"; url: string | null }
  /** « Lire cette Offre » au clic droit dans la page à `url` : la SPA la lit si c'est une Offre à
   * lire. Toujours après la `page` de même adresse. */
  | { type: "lecture_demandee"; url: string }
  /** La réponse à `ouvrir` : `erreur` est `null` si l'onglet est devant. */
  | { type: "ouverture"; dossier: string; erreur: string | null }
  /** Les réponses à `lire` et à `enregistrer` : le résultat, ou l'erreur. */
  | { type: "lecture"; dossier: string; erreur: string | null; lecture: Lecture | null }
  | { type: "instantane"; dossier: string; erreur: string | null; instantane: Instantane | null }
  /** La réponse à `inventorier`, puis à chaque `remplir` : les champs après lui. */
  | { type: "inventaire"; dossier: string; erreur: string | null; inventaire: Inventaire | null }
  | { type: "remplissage"; dossier: string; erreur: string | null; champs: unknown[] | null }
  /** La réponse à `lire_offre`, avec la même `url`. */
  | { type: "offre_lue"; url: string; erreur: string | null; offre: OffreLue | null };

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
  const { type, dossier, url, plan, etats } = donnees;
  if (type === "pret") return { type };
  if (type === "lire_offre" && typeof url === "string") return { type, url };
  if (typeof dossier !== "string") return null;
  if (type === "fermer" || type === "lire" || type === "enregistrer" || type === "inventorier") {
    return { type, dossier };
  }
  if (type === "remplir" && estUnPlan(plan)) return { type, dossier, plan };
  if (type === "marquer" && estUneListe<EtatDeChamp>(etats, { index: "number", etat: "string" })) {
    return { type, dossier, etats };
  }
  if (type === "ouvrir" && typeof url === "string") return { type, dossier, url };
  return null;
}

function estUnPlan(valeur: unknown): valeur is Plan {
  const { fichiers, attente, consignes } = (valeur ?? {}) as Record<string, unknown>;
  return (
    estUneListe(fichiers, { index: "number", nom: "string", contenu: "string" }) &&
    typeof attente === "number" &&
    estUneListe(consignes, { index: "number", valeur: "string" })
  );
}

/** Un tableau d'objets dont les champs ont ces types. */
function estUneListe<T>(valeur: unknown, champs: Record<keyof T & string, string>): valeur is T[] {
  return (
    Array.isArray(valeur) &&
    valeur.every((element: Record<string, unknown> | null) =>
      Object.entries(champs).every(([nom, type]) => typeof element?.[nom] === type),
    )
  );
}
