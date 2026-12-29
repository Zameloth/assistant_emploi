/** Les règles de l'ADR 0006 sur le manifest produit : invisibilité, accès sur un geste, liste
 * blanche d'écriture. Une règle enfreinte donne une ligne ; un manifest conforme, aucune. */

export type Navigateur = "firefox" | "chrome";
export type Manifest = Record<string, unknown>;

const PERMISSIONS = ["activeTab", "scripting", "tabs", "storage", "contextMenus"];
/** Chrome exige la permission `sidePanel` pour déclarer un panneau latéral ; Firefox n'en demande
 * aucune pour `sidebar_action`. */
const PERMISSIONS_DU_PANNEAU: Record<Navigateur, string[]> = {
  firefox: [],
  chrome: ["sidePanel"],
};
const SITES_INTERDITS = /(^|\.)(linkedin|indeed|hellowork)\./i;

function liste(manifest: Manifest, cle: string): string[] {
  return (manifest[cle] as string[] | undefined) ?? [];
}

export function infractions(
  manifest: Manifest,
  navigateur: Navigateur,
  hotesAutorises: readonly string[],
): string[] {
  const resultat: string[] = [];
  for (const cle of ["web_accessible_resources", "content_scripts", "externally_connectable"]) {
    if (cle in manifest) resultat.push(`${cle} : interdit`);
  }

  const permises = [...PERMISSIONS, ...PERMISSIONS_DU_PANNEAU[navigateur]];
  for (const cle of ["permissions", "optional_permissions"]) {
    for (const permission of liste(manifest, cle)) {
      if (!permises.includes(permission)) resultat.push(`${cle} : ${permission} en trop`);
    }
  }

  for (const motif of liste(manifest, "host_permissions")) {
    resultat.push(`host_permissions : ${motif} doit être optionnel`);
  }
  const motifsAutorises = hotesAutorises.map((hote) => `https://${hote}/*`);
  for (const motif of liste(manifest, "optional_host_permissions")) {
    if (!motifsAutorises.includes(motif)) {
      resultat.push(`optional_host_permissions : ${motif} hors de la liste blanche`);
    }
  }
  return [...resultat, ...hotesInterdits(hotesAutorises)];
}

/** Les hôtes qu'une liste blanche ne doit jamais contenir : ces trois sites, et tout joker (il
 * pourrait les couvrir). */
export function hotesInterdits(hotes: readonly string[]): string[] {
  return hotes
    .filter((hote) => SITES_INTERDITS.test(hote) || hote.includes("*"))
    .map((hote) => `liste blanche : ${hote} interdit`);
}
