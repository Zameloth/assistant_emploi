/** « Lire cette page » et « Enregistrer cette page » (#126) : les scripts de lecture de l'app, dans
 * chaque cadre accessible de l'onglet de la Candidature. « Lire cette Offre » (#128) : dans la
 * seule page principale de l'onglet affiché. Lecture seule. */
import { browser } from "wxt/browser";
import { HOTES_LISTE_BLANCHE } from "./liste-blanche";
import type { OngletALire } from "./onglets";

/** Ce qui accompagne toute lecture d'un onglet. */
type Reserves = {
  /** Pourquoi c'est l'onglet actif qui a été lu. */
  repli: string | null;
  /** Les hôtes des iframes visibles que le navigateur n'a pas laissé lire. */
  cadres_ignores: string[];
};
/** `PageLue` et `CadreEnregistre` de `navigateur/port.py`. L'extension transmet les champs sans les
 * regarder : l'app les valide. */
export type Lecture = Reserves & { page: { url: string; titre: string; champs: unknown[] } };
export type Instantane = Reserves & { cadres: { url: string; html: string }[] };
/** `PageDeLOffre` de `web/navigateur.py`. */
export type OffreLue = { url: string; json_ld: string[]; description: string | null };

/** Ce que tout script de lecture de cadres rend du sien. */
type Cadre = { url: string; iframes: { url: string; visible: boolean }[] };

const SANS_ACCES =
  "Page inaccessible : affichez-la, cliquez sur l'icône de l'extension, puis recommencez.";

export async function lirePage({ id, repli }: OngletALire): Promise<Lecture> {
  type CadreLu = Cadre & { titre: string; champs: unknown[] };
  const cadres = await executer<CadreLu>(id, "/lecture.js");
  const { url, titre } = cadres[0];
  return {
    page: { url, titre, champs: cadres.flatMap((cadre) => cadre.champs) },
    repli,
    cadres_ignores: cadresIgnores(cadres),
  };
}

export async function enregistrerPage({ id, repli }: OngletALire): Promise<Instantane> {
  const cadres = await executer<Cadre & { html: string }>(id, "/instantane.js");
  return {
    cadres: cadres.map(({ url, html }) => ({ url, html })),
    repli,
    cadres_ignores: cadresIgnores(cadres),
  };
}

export async function lireOffre(tabId: number): Promise<OffreLue> {
  const [offre] = await executer<OffreLue>(tabId, "/offre.js", { allFrames: false });
  return offre;
}

/** Les cadres accessibles, le principal d'abord, et les hôtes de ceux qui manquent : de quoi
 * trouver celui du formulaire à pré-remplir (#127), sans rien y écrire. */
export async function lireCadres(tabId: number): Promise<{
  cadres: [CadreTrouve, ...CadreTrouve[]];
  ignores: string[];
}> {
  const [principal, ...iframes] = await executerParCadre<Cadre>(tabId, "/lecture.js");
  const trouve = ({ frameId, lu }: Lu<Cadre>) => ({ frameId, url: lu.url });
  return {
    cadres: [trouve(principal), ...iframes.map(trouve)],
    ignores: cadresIgnores([principal.lu, ...iframes.map(({ lu }) => lu)]),
  };
}

type CadreTrouve = { frameId: number; url: string };
type Lu<T> = { frameId: number; lu: T };

async function executer<T>(...args: Parameters<typeof executerParCadre>): Promise<[T, ...T[]]> {
  const [principal, ...iframes] = await executerParCadre<T>(...args);
  return [principal.lu, ...iframes.map(({ lu }) => lu)];
}

/** Le résultat de `fichier` dans chaque cadre accessible, le principal d'abord. Sans accès à la page
 * principale, Chrome échoue en bloc et Firefox rend les seules iframes autorisées : les deux sont
 * une erreur (ADR 0006). */
async function executerParCadre<T>(
  tabId: number,
  fichier: "/lecture.js" | "/instantane.js" | "/offre.js",
  { allFrames } = { allFrames: true },
): Promise<[Lu<T>, ...Lu<T>[]]> {
  const resultats = await browser.scripting
    .executeScript({
      target: { tabId, allFrames },
      files: [fichier],
      // Sans attendre la fin du chargement, comme `pilote` : une page peut ne jamais finir.
      injectImmediately: true,
    })
    .catch((erreur: unknown) => {
      console.error(erreur);
      return [];
    });
  // Un cadre détaché ou en erreur n'a pas de résultat.
  const lus = resultats
    .filter(({ result }) => result != null)
    .map(({ frameId, result }) => ({ frameId, lu: result as T }));
  const principal = lus.find(({ frameId }) => frameId === 0);
  if (principal === undefined) throw new Error(SANS_ACCES);
  return [principal, ...lus.filter((lu) => lu !== principal)];
}

/** Le navigateur omet sans erreur les iframes inaccessibles : on compare celles que la page déclare
 * aux cadres lus, par origine. Greenhouse redirige entre ses hôtes : une iframe de la liste blanche
 * n'est pas signalée si un cadre de la liste, qu'aucune iframe ne déclare, a été lu. */
function cadresIgnores([principal, ...lus]: [Cadre, ...Cadre[]]): string[] {
  const declarees = [principal, ...lus]
    .flatMap(({ iframes }) => iframes)
    .map((iframe) => ({ ...iframe, web: adresseWeb(iframe.url) }));
  const lues = lus.flatMap(({ url }) => adresseWeb(url) ?? []);
  const redirigee = lues.some(
    ({ origin, hostname }) =>
      HOTES_LISTE_BLANCHE.includes(hostname) &&
      !declarees.some(({ web }) => web?.origin === origin),
  );
  const manquantes = declarees.flatMap(({ visible, web }) =>
    visible &&
    web !== null &&
    !lues.some(({ origin }) => origin === web.origin) &&
    !(redirigee && HOTES_LISTE_BLANCHE.includes(web.hostname))
      ? [web.host]
      : [],
  );
  return [...new Set(manquantes)];
}

function adresseWeb(adresse: string): URL | null {
  const url = URL.parse(adresse);
  return url !== null && ["http:", "https:"].includes(url.protocol) ? url : null;
}
