// @vitest-environment node
import { execFile } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterEach, beforeEach, expect, it } from "vitest";

const VERSION = "/addons/addon/{abc}/versions/";

let dossier: string;
let serveur: Server;
let base: string;
/** L'état d'AMO : la version qu'il connaît, et les requêtes d'écriture reçues. */
let version: { statut: string; source: string | null } | null;
let ecritures: string[];
let panne: boolean;

beforeEach(async () => {
  dossier = mkdtempSync(join(tmpdir(), "signer-"));
  mkdirSync(join(dossier, "build"));
  writeFileSync(
    join(dossier, "build/manifest.json"),
    JSON.stringify({
      manifest_version: 3,
      name: "essai",
      version: "1.2.3",
      browser_specific_settings: { gecko: { id: "{abc}" } },
    }),
  );
  writeFileSync(join(dossier, "sources.zip"), "sources");
  // `npx web-ext` se résout depuis le dossier courant.
  symlinkSync(resolve("node_modules"), join(dossier, "node_modules"));
  version = null;
  ecritures = [];
  panne = false;
  serveur = createServer((requete, reponse) => {
    requete.resume();
    const chemin = decodeURIComponent(requete.url!);
    const json = (corps: unknown, statut = 200) => {
      reponse.writeHead(statut, { "content-type": "application/json" }).end(JSON.stringify(corps));
    };
    if (requete.method !== "GET") ecritures.push(`${requete.method} ${chemin}`);
    const detail = () => ({
      id: 7,
      edit_url: "https://amo.test/7",
      source: version!.source,
      file: { status: version!.statut, url: `${base}/signe-1.2.3.xpi` },
    });

    if (panne) return json({ detail: "clé refusée" }, 401);
    if (chemin === "/signe-1.2.3.xpi") return void reponse.end("xpi signé");
    if (chemin === "/addons/upload/") return json({ uuid: "u" });
    if (chemin === "/addons/upload/u/") return json({ uuid: "u", processed: true, valid: true });
    if (requete.method === "PUT") {
      version = { statut: "unreviewed", source: null };
      return json({ version: detail() });
    }
    if (!version || !chemin.startsWith(VERSION)) return json({ detail: "Not found." }, 404);
    if (requete.method === "PATCH") version.source = "sources.zip";
    json(detail());
    // Approuvée après une première consultation.
    if (requete.method === "GET" && version.statut === "unreviewed") version.statut = "public";
  });
  await new Promise<void>((pret) => serveur.listen(0, "127.0.0.1", pret));
  base = `http://127.0.0.1:${(serveur.address() as AddressInfo).port}`;
});
afterEach(() => {
  serveur.closeAllConnections();
  serveur.close();
  rmSync(dossier, { recursive: true, force: true });
});

const signer = () =>
  new Promise<{ code: unknown; sortie: string }>((fini) => {
    execFile(
      "node",
      [resolve("scripts/signer.ts"), "build", "sources.zip"],
      {
        cwd: dossier,
        env: {
          ...process.env,
          WEB_EXT_API_KEY: "cle",
          WEB_EXT_API_SECRET: "secret",
          WEB_EXT_AMO_BASE_URL: base,
        },
      },
      (erreur, stdout, stderr) => fini({ code: erreur?.code ?? 0, sortie: stdout + stderr }),
    );
  });
const xpi = () => join(dossier, "web-ext-artifacts/signe-1.2.3.xpi");

it("envoie une version qu'AMO ne connaît pas", async () => {
  const { code, sortie } = await signer();

  expect(code, sortie).toBe(0);
  expect(ecritures).toEqual([
    "POST /addons/upload/",
    "PUT /addons/addon/{abc}/",
    `PATCH ${VERSION}7/`,
  ]);
  expect(readFileSync(xpi(), "utf-8")).toBe("xpi signé");
}, 30_000);

it("reprend une version déjà envoyée, sans la renvoyer", async () => {
  version = { statut: "unreviewed", source: "sources.zip" };

  const { code, sortie } = await signer();

  expect(code, sortie).toBe(0);
  expect(ecritures).toEqual([]);
  expect(readFileSync(xpi(), "utf-8")).toBe("xpi signé");
}, 30_000);

it("envoie les sources qui manquent à une version reprise", async () => {
  version = { statut: "public", source: null };

  const { code, sortie } = await signer();

  expect(code, sortie).toBe(0);
  expect(ecritures).toEqual([`PATCH ${VERSION}7/`]);
}, 30_000);

it("échoue sans attendre sur une version refusée par AMO", async () => {
  version = { statut: "disabled", source: "sources.zip" };

  const { code, sortie } = await signer();

  expect(code).not.toBe(0);
  expect(sortie).toContain("refusé ou désactivé");
  expect(existsSync(xpi())).toBe(false);
}, 30_000);

it("n'envoie rien quand AMO répond une erreur", async () => {
  panne = true;

  const { code, sortie } = await signer();

  expect(code).not.toBe(0);
  expect(sortie).toContain("401");
  expect(ecritures).toEqual([]);
}, 30_000);
