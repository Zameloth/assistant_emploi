import type { components } from "@/api/schema";

type Suggestion = components["schemas"]["SuggestionAffichee"];

/** Le nom d'une Suggestion, partagé par « À confirmer » et les badges de l'onglet Candidatures. */
export const LIBELLES_SUGGESTION: Record<Suggestion["type"], string> = {
  relance: "Relance",
  sans_reponse: "Passer à « sans réponse »",
  abandon: "Abandonner la Candidature",
  entretien: "Entretien",
  refus: "Refus reçu",
  reponse: "Réponse reçue",
  accuse_reception: "Accusé de réception",
  profil_transmis: "Profil transmis",
  reouverture: "Rouvrir la Candidature (Entretien proposé)",
  relance_detectee: "Relance envoyée",
  envoi_detecte: "Envoi par email",
};

export type TypeEntretien = NonNullable<Suggestion["type_entretien"]>;

export const TYPES_ENTRETIEN: readonly (readonly [TypeEntretien, string])[] = [
  ["rh", "RH"],
  ["technique", "Technique"],
  ["cas_pratique", "Cas pratique"],
  ["manager", "Manager"],
  ["autre", "Autre"],
];

type Decision = NonNullable<components["schemas"]["FicheAffichee"]["decision"]>;

/** La décision au Tri, telle que la disent la fiche de l'Offre et « Fusionner ». */
export const LIBELLES_DECISION: Record<Decision, string> = {
  postulee: "Je postule",
  ecartee: "Pas intéressé",
  plus_tard: "Gardée pour plus tard",
  ignoree: "Ignorée : restée sans décision",
};
