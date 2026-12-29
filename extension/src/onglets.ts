/** L'onglet de chaque Candidature (#118) : celui que l'extension a ouvert sur son Offre. Un onglet
 * ouvert à la main n'est lié à aucune Candidature, donc jamais fermé.
 *
 * Le lien vit dans `storage.session` : les identifiants d'onglet ne valent que jusqu'à la fermeture
 * du navigateur, et un lien périmé pourrait désigner un onglet ouvert à la main. Une clé par
 * Candidature : deux panneaux (un par fenêtre) n'écrasent pas leurs liens. */
import { browser } from "wxt/browser";

const PREFIXE = "onglet:";

/** Ouvre l'Offre dans un nouvel onglet, ou remet devant celui de la Candidature s'il existe
 * encore. */
export async function ouvrirOnglet(dossier: string, url: string): Promise<void> {
  if (!estWeb(url)) {
    throw new Error("Le lien de l'Offre n'est pas une adresse http ou https.");
  }
  if (await remettreDevant(await ongletDe(dossier))) return;
  const { id } = await browser.tabs.create({ url, active: true });
  await browser.storage.session.set({ [PREFIXE + dossier]: id });
}

/** Ferme l'onglet de la Candidature, et l'oublie ; sans effet s'il n'existe pas ou plus. */
export async function fermerOnglet(dossier: string): Promise<void> {
  const id = await ongletDe(dossier);
  if (id === undefined) return;
  await browser.storage.session.remove(PREFIXE + dossier);
  await browser.tabs.remove(id).catch(() => {}); // déjà fermé à la main
}

export type OngletALire = {
  id: number;
  /** Pourquoi c'est l'onglet actif, et non celui de la Candidature ; `null` si c'est le sien. */
  repli: string | null;
};

/** L'onglet de la Candidature, affiché ou non ; à défaut l'onglet actif de la fenêtre du panneau
 * (#118). `geste` : ce qu'on y fait, pour la raison du repli. Rejette s'il n'affiche pas de page
 * web. */
export async function ongletALire(
  dossier: string,
  geste: "lu" | "rempli" = "lu",
): Promise<OngletALire> {
  const lie = await ongletDe(dossier);
  const sien = lie === undefined ? null : await browser.tabs.get(lie).catch(() => null);
  const onglet = sien ?? (await ongletActif()) ?? null;
  if (onglet?.id === undefined || !estWeb(onglet.url)) {
    throw new Error(
      `${sien ? "L'onglet de cette Candidature" : "L'onglet actif"} n'affiche pas de page web.`,
    );
  }
  if (sien) return { id: onglet.id, repli: null };
  const raison =
    lie === undefined
      ? "aucun onglet n'a été ouvert pour cette Candidature"
      : "l'onglet de cette Candidature est fermé";
  return { id: onglet.id, repli: `Onglet actif ${geste} : ${raison}.` };
}

/** L'adresse de l'onglet affiché dans la fenêtre du panneau ; `null` si ce n'est pas une page
 * web. */
export async function adresseDeLOngletActif(): Promise<string | null> {
  const actif = await ongletActif();
  return actif?.url !== undefined && estWeb(actif.url) ? actif.url : null;
}

/** L'onglet affiché, s'il est encore à `url` : l'Offre proposée est celle de cette page. */
export async function ongletActifSur(url: string): Promise<number> {
  const actif = await ongletActif();
  if (actif?.id === undefined || !estWeb(url) || actif.url !== url) {
    throw new Error("La page affichée a changé : recommencez.");
  }
  return actif.id;
}

/** La Candidature de l'onglet affiché dans la fenêtre du panneau, s'il en a une. */
export async function candidatureDeLOngletActif(): Promise<string | null> {
  const actif = await ongletActif();
  if (actif?.id === undefined) return null;
  const liens = await browser.storage.session.get(null);
  const lien = Object.entries(liens).find(
    ([cle, id]) => cle.startsWith(PREFIXE) && id === actif.id,
  );
  return lien ? lien[0].slice(PREFIXE.length) : null;
}

/** L'onglet affiché dans la fenêtre du panneau. */
async function ongletActif() {
  return (await browser.tabs.query({ active: true, currentWindow: true }))[0];
}

function estWeb(url: string | undefined): boolean {
  return ["http:", "https:"].includes(URL.parse(url ?? "")?.protocol ?? "");
}

async function ongletDe(dossier: string): Promise<number | undefined> {
  const cle = PREFIXE + dossier;
  return (await browser.storage.session.get<Record<string, number | undefined>>(cle))[cle];
}

/** Faux si l'onglet n'existe plus. Un onglet qui existe mais résiste est une erreur, pas une raison
 * d'en ouvrir un second. */
async function remettreDevant(id: number | undefined): Promise<boolean> {
  if (id === undefined) return false;
  const onglet = await browser.tabs.get(id).catch(() => null); // fermé à la main
  if (onglet === null) return false;
  await browser.tabs.update(id, { active: true });
  await browser.windows.update(onglet.windowId, { focused: true });
  return true;
}
