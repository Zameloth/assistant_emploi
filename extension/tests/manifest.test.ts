// @vitest-environment node
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "wxt";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { HOTES_LISTE_BLANCHE } from "../src/liste-blanche";
import { hotesInterdits, infractions, type Manifest, type Navigateur } from "./regles-manifest";

const RACINE = fileURLToPath(new URL("..", import.meta.url));

describe.each<Navigateur>(["firefox", "chrome"])("le manifest produit pour %s", (navigateur) => {
  let sortie: string;
  let manifest: Manifest;

  beforeAll(async () => {
    sortie = await mkdtemp(join(tmpdir(), "extension-"));
    await build({ root: RACINE, browser: navigateur, outDir: sortie, logger: MUET });
    const chemin = join(sortie, `${navigateur}-mv3`, "manifest.json");
    manifest = JSON.parse(await readFile(chemin, "utf-8"));
  }, 60_000);

  afterAll(() => rm(sortie, { recursive: true, force: true }));

  it("respecte les règles de l'ADR 0006", () => {
    expect(infractions(manifest, navigateur, HOTES_LISTE_BLANCHE)).toEqual([]);
  });

  it("déclare les accès dont l'extension a besoin", () => {
    expect(manifest.permissions).toEqual(
      expect.arrayContaining(["activeTab", "scripting", "tabs", "storage", "contextMenus"]),
    );
    expect(manifest.optional_host_permissions).toEqual([
      "https://boards.greenhouse.io/*",
      "https://job-boards.greenhouse.io/*",
      "https://boards.eu.greenhouse.io/*",
      "https://job-boards.eu.greenhouse.io/*",
      "https://jobs.ashbyhq.com/*",
      "https://jobs.lever.co/*",
      "https://jobs.eu.lever.co/*",
    ]);
  });

  it("se met à jour depuis les releases du dépôt, sous Firefox seulement", () => {
    const reglages = manifest.browser_specific_settings as
      { gecko: { update_url: string } } | undefined;
    expect(reglages?.gecko.update_url).toBe(
      navigateur === "firefox"
        ? "https://github.com/Zameloth/assistant_emploi/releases/latest/download/updates.json"
        : undefined,
    );
  });

  it("a une icône, dont le clic ouvre le panneau depuis l'arrière-plan", () => {
    expect(manifest.action).toBeDefined();
    expect(manifest.background).toBeDefined();
  });

  it("n'affiche dans ses pages que des cadres https, ou l'app servie sur ce poste", () => {
    expect(manifest.content_security_policy).toEqual({
      extension_pages:
        "script-src 'self'; object-src 'self'; frame-src https: http://localhost:* http://127.0.0.1:*",
    });
  });

  it("a un panneau latéral et une page d'options", () => {
    const panneau =
      navigateur === "firefox"
        ? (manifest.sidebar_action as { default_panel: string }).default_panel
        : (manifest.side_panel as { default_path: string }).default_path;
    expect(panneau).toBe("sidepanel.html");
    expect((manifest.options_ui as { page: string }).page).toBe("options.html");
  });

  it.each([
    ["une web_accessible_resources", { web_accessible_resources: [{ resources: ["a.js"] }] }],
    ["un content_scripts", { content_scripts: [{ matches: ["https://boards.greenhouse.io/*"] }] }],
    ["un accès ouvert aux pages", { externally_connectable: { matches: ["https://a.example/*"] } }],
    ["une permission de plus", { permissions: ["webNavigation"] }],
    ["une permission optionnelle de plus", { optional_permissions: ["cookies"] }],
    ["un hôte exigé", { host_permissions: ["https://boards.greenhouse.io/*"] }],
    ["un hôte hors liste blanche", { optional_host_permissions: ["https://*.linkedin.com/*"] }],
  ])("serait refusé avec %s", (_, ajout) => {
    expect(infractions({ ...manifest, ...ajout }, navigateur, HOTES_LISTE_BLANCHE)).toHaveLength(1);
  });
});

describe("la liste blanche d'écriture", () => {
  it.each(["linkedin.com", "www.linkedin.com", "fr.indeed.com", "www.hellowork.com", "*.com"])(
    "ne peut pas contenir %s",
    (hote) => {
      expect(hotesInterdits([...HOTES_LISTE_BLANCHE, hote])).toEqual([
        `liste blanche : ${hote} interdit`,
      ]);
    },
  );
});

const rien = () => {};
const MUET = {
  debug: rien,
  log: rien,
  info: rien,
  warn: rien,
  error: console.error,
  fatal: console.error,
  success: rien,
  level: 0,
};
