// @vitest-environment node
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";
import { depotJetable } from "./depot-jetable";

let depot: ReturnType<typeof depotJetable>;

beforeEach(() => {
  depot = depotJetable();
});
afterEach(() => depot.supprimer());

function commit(message: string, fichier: string) {
  const chemin = join(depot.dossier, fichier);
  mkdirSync(dirname(chemin), { recursive: true });
  writeFileSync(chemin, message);
  depot.git("add", ".");
  depot.git("commit", "--quiet", "-m", message);
}

const notes = (tag: string) => depot.lancer(resolve("scripts/notes.sh"), tag).stdout.trim();

it("liste les commits de l'extension depuis le tag précédent, sans les montées de version", () => {
  commit("Extension : squelette (#1)", "extension/a.ts");
  depot.git("tag", "extension-v0.1.0");
  commit("Extension : panneau (#2)", "extension/a.ts");
  commit("Collecte : nouvelle source (#3)", "src/collecte.py");
  commit("Lecture des iframes (#4)", "src/assistant_emploi/navigateur/lecture_dom.js");
  commit("Extension 0.2.0", "extension/package.json");
  depot.git("tag", "extension-v0.2.0");

  expect(notes("extension-v0.2.0")).toBe("- Lecture des iframes (#4)\n- panneau (#2)");
  expect(notes("extension-v0.1.0")).toBe("- squelette (#1)");
});

it("le dit quand rien n'a changé", () => {
  commit("Extension : squelette (#1)", "extension/a.ts");
  depot.git("tag", "extension-v0.1.0");
  commit("Extension 0.1.1", "extension/package.json");
  depot.git("tag", "extension-v0.1.1");

  expect(notes("extension-v0.1.1")).toBe("Aucun changement dans l'extension.");
});
