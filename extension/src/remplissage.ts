/** « Pré-remplir » (#127) : le script de remplissage de l'app, dans le seul cadre du formulaire, et
 * seulement s'il est sur la liste blanche. L'extension n'a pas de plan à elle : elle rend
 * l'inventaire des champs, puis applique les fichiers, les textes et les contours que l'app lui
 * donne (`navigateur/pre_remplissage.py`), dans l'ordre de `_remplir` de `navigateur/cdp.py`. Jamais
 * de soumission, de changement d'étape ni de clic. */
import { browser } from "wxt/browser";
import { lireCadres } from "./lecture";
import { ecritureAutorisee, HOTES_LISTE_BLANCHE, siteRefuse } from "./liste-blanche";
import type { OngletALire } from "./onglets";

/** `ChampDuFormulaire` de `navigateur/pre_remplissage.py`, que l'extension transmet sans le
 * regarder. */
type Champ = unknown;
export type Inventaire = {
  /** L'adresse de la page, et celle du cadre du formulaire (la page elle-même, ou une iframe). */
  page: string;
  cadre: string;
  champs: Champ[];
  /** Pourquoi c'est l'onglet actif qui est rempli. */
  repli: string | null;
};
export type Plan = {
  /** Les PDF à joindre, en base64 : `executeScript` ne passe que du JSON sous Chrome. */
  fichiers: { index: number; nom: string; contenu: string }[];
  /** Les secondes à laisser à la page après les fichiers. */
  attente: number;
  consignes: { index: number; valeur: string }[];
};
export type EtatDeChamp = { index: number; etat: string };

type Cible = { tabId: number; frameId: number };

/** Le cadre où le script de remplissage est installé, par Candidature : n'y entre qu'un cadre de
 * la liste blanche. Perdu avec le panneau, comme le pré-remplissage en cours. */
const cibles = new Map<string, Cible>();

const A_LA_MAIN = "remplissez le formulaire vous-même depuis la vue Envoi.";
const ATS_INCONNU = `Le pré-remplissage ne connaît pas encore le formulaire de cette page (seulement Greenhouse, Ashby et Lever) : ${A_LA_MAIN}`;
const FORMULAIRE_ILLISIBLE =
  "Le formulaire est intégré à cette page depuis un autre site : autorisez les formulaires intégrés dans les réglages de l'extension, puis recommencez.";
const PAGE_CHANGEE = "La page a changé pendant le pré-remplissage : recommencez.";

export async function inventorier(
  dossier: string,
  { id: tabId, repli }: OngletALire,
): Promise<Inventaire> {
  cibles.delete(dossier);
  const { cadres, ignores } = await lireCadres(tabId);
  const page = cadres[0].url;
  // Le refus de la page vaut pour les formulaires qu'elle intègre.
  const refus = siteRefuse(page);
  if (refus !== null) {
    throw new Error(
      `Pas de pré-remplissage sur ${refus} (ses conditions d'utilisation l'interdisent) : ${A_LA_MAIN}`,
    );
  }
  const formulaire = cadres.find(({ url }) => ecritureAutorisee(url));
  if (formulaire === undefined) {
    const integre = ignores.some((hote) => HOTES_LISTE_BLANCHE.includes(hote));
    throw new Error(integre ? FORMULAIRE_ILLISIBLE : ATS_INCONNU);
  }
  const cible = { tabId, frameId: formulaire.frameId };
  await browser.scripting.executeScript({
    target: { tabId, frameIds: [cible.frameId] },
    files: ["/remplissage.js"],
    injectImmediately: true,
  });
  const champs = await appeler<Champ[]>(cible, "inventorier");
  await appeler(cible, "memoriser");
  cibles.set(dossier, cible);
  return { page, cadre: formulaire.url, champs, repli };
}

/** Applique le plan, puis rend le nouvel inventaire. */
export async function remplir(dossier: string, plan: Plan): Promise<Champ[]> {
  const cible = cibleDe(dossier);
  for (const { index, nom, contenu } of plan.fichiers) {
    await appeler(cible, "joindre", index, nom, contenu);
  }
  if (plan.fichiers.length > 0) {
    await new Promise((fini) => setTimeout(fini, plan.attente * 1000));
    await appeler(cible, "restaurer");
  }
  for (const { index, valeur } of plan.consignes) await appeler(cible, "remplir", index, valeur);
  return appeler<Champ[]>(cible, "inventorier");
}

/** Montre l'état de chaque champ dans la page, par un contour. */
export async function marquer(dossier: string, etats: EtatDeChamp[]): Promise<void> {
  await appeler(cibleDe(dossier), "marquer", etats);
}

function cibleDe(dossier: string): Cible {
  const cible = cibles.get(dossier);
  if (cible === undefined) throw new Error(PAGE_CHANGEE);
  return cible;
}

/** Appelle une fonction de `remplissage_dom.js` (`__ae`), dans le monde isolé où il est installé.
 * Il disparaît avec le document : une page rechargée n'est jamais remplie. */
async function appeler<T>({ tabId, frameId }: Cible, nom: string, ...args: unknown[]): Promise<T> {
  const [lu] = await browser.scripting
    .executeScript({
      target: { tabId, frameIds: [frameId] },
      // Exécutée dans la page : rien d'extérieur à la fonction n'y existe.
      func: (fonction: string, valeurs: unknown[]) => {
        const { __ae } = globalThis as {
          __ae?: Record<string, (...valeurs: unknown[]) => unknown>;
        };
        return __ae ? { rendu: __ae[fonction]!(...valeurs) ?? null } : null;
      },
      args: [nom, args],
      injectImmediately: true,
    })
    .catch((erreur: unknown) => {
      console.error(erreur);
      return [];
    });
  if (lu?.result == null) throw new Error(PAGE_CHANGEE);
  return lu.result.rendu as T;
}
