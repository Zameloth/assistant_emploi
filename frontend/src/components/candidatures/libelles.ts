import type { components } from "@/api/schema";

export type Candidature = components["schemas"]["CandidatureDuPipeline"];
export type Detail = components["schemas"]["CandidatureDetaillee"];

export const LIBELLES_ETAT: Record<Candidature["etat"], string> = {
  en_preparation: "En préparation",
  prete: "Prête",
  envoyee: "Envoyée",
  en_entretien: "En entretien",
  offre_recue: "Offre reçue",
  abandonnee: "Abandonnée",
  acceptee: "Acceptée",
  refusee: "Refusée",
  declinee: "Déclinée",
  sans_reponse: "Sans réponse",
};

export const LIBELLES_EVENEMENT: Record<Detail["journal"][number]["type"], string> = {
  envoi: "Envoi",
  accuse_reception: "Accusé de réception",
  profil_transmis: "Profil transmis",
  relance: "Relance",
  entretien: "Entretien",
  reponse: "Réponse",
  changement_etat: "Changement d'état",
  note: "Note",
};

export type Evenement = Detail["journal"][number];
