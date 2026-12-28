/** « Lire cette page » et « Enregistrer cette page » (#126) : les scripts de lecture de l'app, dans
 * chaque cadre accessible de l'onglet de la Candidature. Lecture seule. */
import { browser } from "wxt/browser";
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

/** Ce que tout script de lecture rend de son cadre. */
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

/** Le résultat de `fichier` dans chaque cadre accessible, le principal d'abord. Sans accès à la page
 * principale, Chrome échoue en bloc et Firefox rend les seules iframes autorisées : les deux sont
 * une erreur (ADR 0006). */
async function executer<T extends Cadre>(
  tabId: number,
  fichier: "/lecture.js" | "/instantane.js",
): Promise<[T, ...T[]]> {
  const resultats = await browser.scripting
    .executeScript({
      target: { tabId, allFrames: true },
      files: [fichier],
      // Sans attendre la fin du chargement, comme `pilote` : une page peut ne jamais finir.
      injectImmediately: true,
    })
    .catch((erreur: unknown) => {
      console.error(erreur);
      return [];
    });
  // Un cadre détaché ou en erreur n'a pas de résultat.
  const lus = resultats.filter(({ result }) => result != null);
  const principal = lus.find(({ frameId }) => frameId === 0);
  if (principal === undefined) throw new Error(SANS_ACCES);
  const iframes = lus.filter((lu) => lu !== principal);
  return [principal.result as T, ...iframes.map(({ result }) => result as T)];
}

/** Le navigateur omet sans erreur les iframes inaccessibles : on compare celles que la page déclare
 * aux cadres lus, par origine. Un cadre lu qu'aucune iframe ne déclare est une iframe redirigée
 * (Greenhouse le fait entre ses hôtes) : il en explique une manquante. */
function cadresIgnores([principal, ...lus]: [Cadre, ...Cadre[]]): string[] {
  const declarees = [principal, ...lus]
    .flatMap(({ iframes }) => iframes)
    .map((iframe) => ({ ...iframe, web: adresseWeb(iframe.url) }));
  const originesLues = lus.flatMap(({ url }) => adresseWeb(url)?.origin ?? []);
  const manquantes = declarees.flatMap(({ visible, web }) =>
    visible && web !== null && !originesLues.includes(web.origin) ? [web] : [],
  );
  const redirigees = originesLues.filter(
    (origine) => !declarees.some(({ web }) => web?.origin === origine),
  );
  if (redirigees.length >= manquantes.length) return [];
  return [...new Set(manquantes.map(({ host }) => host))];
}

function adresseWeb(adresse: string): URL | null {
  const url = URL.parse(adresse);
  return url !== null && ["http:", "https:"].includes(url.protocol) ? url : null;
}
