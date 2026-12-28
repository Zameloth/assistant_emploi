/** La liste blanche d'écriture (ADR 0006) : les seuls sites où l'extension peut écrire, ceux des
 * ATS que reconnaît `reconnaitre_ats` (`navigateur/pre_remplissage.py`, un test vérifie l'accord).
 *
 * Source unique : le manifest en tire ses permissions d'hôte optionnelles, et le code
 * d'injection doit refuser toute page dont l'hôte n'y est pas. LinkedIn, Indeed et HelloWork n'y
 * entrent jamais. Hôtes exacts, sans joker. */
export const HOTES_LISTE_BLANCHE: readonly string[] = [
  // Greenhouse
  "boards.greenhouse.io",
  "job-boards.greenhouse.io",
  "boards.eu.greenhouse.io",
  "job-boards.eu.greenhouse.io",
];

/** Les motifs du manifest : `https` seulement. */
export const MOTIFS_LISTE_BLANCHE: string[] = HOTES_LISTE_BLANCHE.map(
  (hote) => `https://${hote}/*`,
);
