/** L'adresse de l'app sur le tailnet, réglée dans la page d'options et gardée dans `storage`. */
import { browser } from "wxt/browser";

const CLE = "adresseApp";
const HOTES_LOCAUX = ["localhost", "127.0.0.1"];

/** L'origine de l'adresse saisie ; `null` si elle ne peut pas être celle de l'app : `https`
 * (`tailscale serve`), ou `http` sur ce poste pour le développement. */
function origineApp(saisie: string): string | null {
  const url = URL.parse(saisie.trim());
  if (url === null || url.username || url.password) return null;
  const local = url.protocol === "http:" && HOTES_LOCAUX.includes(url.hostname);
  return url.protocol === "https:" || local ? url.origin : null;
}

export async function lireAdresseApp(): Promise<string | null> {
  const valeurs = await browser.storage.local.get<{ [CLE]?: string }>(CLE);
  return valeurs[CLE] ?? null;
}

/** Garde l'origine de l'adresse saisie et la rend ; `null`, sans rien changer, si elle est
 * refusée. */
export async function enregistrerAdresseApp(saisie: string): Promise<string | null> {
  const origine = origineApp(saisie);
  if (origine !== null) await browser.storage.local.set({ [CLE]: origine });
  return origine;
}
