// @vitest-environment node
import { cpSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";
import { depotJetable } from "./depot-jetable";

let depot: ReturnType<typeof depotJetable>;

/** Un dépôt poussé sur une origine locale, avec le vrai script et des vérifications factices. */
function preparer(verifier = "node -e 0") {
  depot = depotJetable();
  mkdirSync(join(depot.dossier, "extension/scripts"), { recursive: true });
  cpSync("scripts/release.sh", join(depot.dossier, "extension/scripts/release.sh"));
  const paquet = { name: "essai", version: "0.9.0" };
  ecrire("package.json", JSON.stringify({ ...paquet, scripts: { verifier } }));
  ecrire(
    "package-lock.json",
    JSON.stringify({ ...paquet, lockfileVersion: 3, packages: { "": paquet } }),
  );
  ecrire(".gitignore", "node_modules/\n");
  const origine = join(depot.racine, "origine.git");
  depot.git("init", "--quiet", "--bare", origine);
  depot.git("remote", "add", "origin", origine);
  depot.git("add", ".");
  depot.git("commit", "--quiet", "-m", "Début");
  depot.git("push", "--quiet", "origin", "main");
}

const ecrire = (nom: string, contenu: string) =>
  writeFileSync(join(depot.dossier, "extension", nom), contenu);
const release = (version: string) => depot.lancer("extension/scripts/release.sh", version);
const surOrigine = (ref: string) => depot.git("ls-remote", "origin", ref).split("\t")[0];

beforeEach(() => preparer());
afterEach(() => depot.supprimer());

it("monte la version, committe, tague et pousse le tout", () => {
  const { status, stderr } = release("0.10.0");

  expect(status, stderr).toBe(0);
  const tete = depot.git("rev-parse", "HEAD");
  expect(surOrigine("refs/heads/main")).toBe(tete);
  expect(surOrigine("refs/tags/extension-v0.10.0")).toBe(tete);
  expect(depot.git("log", "-1", "--format=%B")).toBe(
    "Extension 0.10.0\n\nRelease-Extension: 0.10.0",
  );
  for (const nom of ["package.json", "package-lock.json"]) {
    const contenu = readFileSync(join(depot.dossier, "extension", nom), "utf-8");
    expect(JSON.parse(contenu).version).toBe("0.10.0");
  }
  expect(depot.git("status", "--porcelain")).toBe("");
});

function refuse(version: string, raison: string) {
  const avant = depot.git("rev-parse", "HEAD");
  const { status, stderr } = release(version);
  expect(status).not.toBe(0);
  expect(stderr).toContain(raison);
  expect(depot.git("rev-parse", "HEAD")).toBe(avant);
  expect(surOrigine("refs/tags/extension-v*")).toBe("");
}

it.each(["", "1.0", "v1.0.0", "1.0.0-beta"])("refuse la version « %s »", (version) => {
  refuse(version, "version attendue");
});

it.each(["0.9.0", "0.8.5"])("refuse la %s, qui ne suit pas la 0.9.0", (version) => {
  refuse(version, "ne suit pas");
});

it("refuse une autre branche que main", () => {
  depot.git("switch", "--quiet", "-c", "essai");
  refuse("1.0.0", "n'est pas main");
});

it("refuse un dépôt modifié", () => {
  ecrire("nouveau.ts", "");
  refuse("1.0.0", "pas commitées");
});

it("refuse des commits non poussés", () => {
  depot.git("commit", "--quiet", "--allow-empty", "-m", "En avance");
  refuse("1.0.0", "diffère d'origin/main");
});

it("refuse un tag existant", () => {
  depot.git("tag", "extension-v1.0.0");
  refuse("1.0.0", "existe déjà");
});

it("s'arrête quand les vérifications échouent", () => {
  depot.supprimer();
  preparer("node -e 'process.exit(1)'");
  refuse("1.0.0", "");
});
