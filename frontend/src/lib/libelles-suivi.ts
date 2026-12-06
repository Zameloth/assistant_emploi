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

/** Un Entretien se confirme avec sa date et son type : depuis le détail de la suggestion. */
export const TYPES_AVEC_ENTRETIEN: readonly Suggestion["type"][] = ["entretien", "reouverture"];

export type TypeEntretien = NonNullable<Suggestion["type_entretien"]>;

export const TYPES_ENTRETIEN: readonly (readonly [TypeEntretien, string])[] = [
  ["rh", "RH"],
  ["technique", "Technique"],
  ["cas_pratique", "Cas pratique"],
  ["manager", "Manager"],
  ["autre", "Autre"],
];
