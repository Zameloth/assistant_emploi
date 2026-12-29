/** Les scripts DOM de l'app, seule source (ADR 0006) : le build en tire les fichiers que
 * l'extension exécute dans les pages, assemblés comme `_script` de `navigateur/cdp.py`. */
import { readFile } from "node:fs/promises";

const DOSSIER = new URL("../../src/assistant_emploi/navigateur/", import.meta.url);

/** Le fichier de l'extension, et le script de l'app qu'il exécute. */
export const FICHIERS = {
  "lecture.js": "lecture_dom.js",
  "instantane.js": "instantane_dom.js",
  "offre.js": "offre_dom.js",
  // Le seul qui écrit : `src/remplissage.ts` ne l'injecte que sur la liste blanche.
  "remplissage.js": "remplissage_dom.js",
};

const lire = (nom: string) => readFile(new URL(nom, DOSSIER), "utf-8");

export async function scriptsDom(): Promise<{ relativeDest: string; contents: string }[]> {
  const commun = await lire("dom_commun.js");
  return Promise.all(
    Object.entries(FICHIERS).map(async ([relativeDest, source]) => ({
      relativeDest,
      contents: `(() => {\n${commun}\n${await lire(source)}\n})();\n`,
    })),
  );
}
