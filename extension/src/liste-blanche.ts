/** La liste blanche d'écriture (ADR 0006) : les seuls sites où l'extension peut écrire, ceux des
 * ATS que reconnaît `reconnaitre_ats` (`navigateur/pre_remplissage.py`, un test vérifie l'accord).
 *
 * Source unique : le manifest en tire ses permissions d'hôte optionnelles, et le code qui écrit
 * dans une page doit refuser celle dont l'hôte n'y est pas (la lecture, elle, est permise partout,
 * sur un geste). LinkedIn, Indeed et HelloWork n'y entrent jamais. Hôtes exacts, sans joker. */
export const HOTES_LISTE_BLANCHE: readonly string[] = [
  // Greenhouse
  "boards.greenhouse.io",
  "job-boards.greenhouse.io",
  "boards.eu.greenhouse.io",
  "job-boards.eu.greenhouse.io",
  // Ashby
  "jobs.ashbyhq.com",
  // Lever
  "jobs.lever.co",
  "jobs.eu.lever.co",
];

/** L'extension peut-elle écrire dans un document à cette adresse ? En `https` seulement, comme les
 * motifs du manifest. */
export function ecritureAutorisee(adresse: string): boolean {
  const url = URL.parse(adresse);
  return url?.protocol === "https:" && HOTES_LISTE_BLANCHE.includes(url.host);
}

/** Les sites dont les conditions d'utilisation interdisent l'automatisation, comme dans
 * `reconnaitre_ats`. */
const SITES_REFUSES: [RegExp, string][] = [
  [/(^|\.)linkedin\.[a-z.]+$/, "LinkedIn"],
  [/(^|\.)indeed\.[a-z.]+$/, "Indeed"],
  [/(^|\.)hellowork\.[a-z.]+$/, "HelloWork"],
];

/** Le nom du site refusé à cette adresse, `null` ailleurs. */
export function siteRefuse(adresse: string): string | null {
  const hote = URL.parse(adresse)?.hostname ?? "";
  return SITES_REFUSES.find(([motif]) => motif.test(hote))?.[1] ?? null;
}

/** Les motifs du manifest : `https` seulement. */
export const MOTIFS_LISTE_BLANCHE: string[] = HOTES_LISTE_BLANCHE.map(
  (hote) => `https://${hote}/*`,
);
