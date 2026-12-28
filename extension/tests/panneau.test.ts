import { readFile } from "node:fs/promises";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import { enregistrerAdresseApp } from "../src/adresse-app";
import { installerFauxOnglets } from "./faux-onglets";

const APP = "https://assistant.exemple.ts.net";
const PIXELIA = "Pixelia_2026-12-03";
const EMBRUN = "Embrun_2026-12-04";
const URL_PIXELIA = "https://boards.greenhouse.io/pixelia/jobs/4000001";
const URL_EMBRUN = "https://embrun.example.com/offres/7";

let onglets: ReturnType<typeof installerFauxOnglets>;

const cadre = () => document.querySelector("iframe");
const aide = () => document.querySelector("[role=status]")!.textContent;

/** Le panneau tel que le navigateur l'ouvre. `recus` : ce que la SPA reçoit, avec l'origine à
 * laquelle le message est destiné ; `dire` : un message arrivé au panneau, par défaut de la SPA. */
async function ouvrirPanneau() {
  const html = await readFile("entrypoints/sidepanel/index.html", "utf-8");
  document.body.innerHTML = new DOMParser().parseFromString(html, "text/html").body.innerHTML;
  vi.resetModules();
  await import("../entrypoints/sidepanel/main");
  await vi.waitFor(() => expect(cadre() ?? document.querySelector("button")).not.toBeNull());
  const recus: [unknown, string][] = [];
  const spa = cadre()?.contentWindow;
  if (spa) {
    vi.spyOn(spa, "postMessage").mockImplementation(((message: unknown, origine: string) => {
      recus.push([message, origine]);
    }) as never);
  }
  return {
    recus,
    dire: (data: unknown, { origin = APP, source = spa as Window | null | undefined } = {}) =>
      window.dispatchEvent(new MessageEvent("message", { data, origin, source })),
  };
}

const affichee = (dossier: string | null) => [{ type: "onglet", dossier }, APP];

beforeEach(async () => {
  vi.restoreAllMocks();
  fakeBrowser.reset();
  onglets = installerFauxOnglets();
  await enregistrerAdresseApp(APP);
});
afterEach(() => {
  vi.useRealTimers();
});

describe("le panneau", () => {
  it("affiche l'app réglée dans les options, qui peut écrire dans le presse-papiers", async () => {
    await ouvrirPanneau();

    expect(cadre()!.src).toBe(`${APP}/candidatures`);
    expect(cadre()!.allow).toContain("clipboard-write");
  });

  it("sans adresse réglée, renvoie aux options, puis affiche l'app dès qu'elle l'est", async () => {
    fakeBrowser.reset();
    const ouvrirOptions = vi
      .spyOn(fakeBrowser.runtime, "openOptionsPage")
      .mockResolvedValue(undefined as never);
    await ouvrirPanneau();

    expect(cadre()).toBeNull();
    document.querySelector("button")!.click();
    expect(ouvrirOptions).toHaveBeenCalled();

    await enregistrerAdresseApp(APP);
    await vi.waitFor(() => expect(cadre()?.src).toBe(`${APP}/candidatures`));
  });

  it("dit à la SPA la Candidature de l'onglet, puis suit l'onglet actif", async () => {
    const { recus, dire } = await ouvrirPanneau();

    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toEqual([affichee(null)]));

    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(affichee(PIXELIA)));
    dire({ type: "ouvrir", dossier: EMBRUN, url: URL_EMBRUN });
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(affichee(EMBRUN)));

    await onglets.activer(onglets.id(URL_PIXELIA));
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(affichee(PIXELIA)));
  });

  it("ignore les onglets d'une autre fenêtre", async () => {
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toHaveLength(1));

    await onglets.ouvrirALaMain("https://example.com/", 2);
    await new Promise((r) => setTimeout(r, 20));

    expect(recus).toHaveLength(1);
  });

  it("répond à « Ouvrir » : l'onglet est ouvert, ou pourquoi il ne l'est pas", async () => {
    const { recus, dire } = await ouvrirPanneau();

    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    await vi.waitFor(() =>
      expect(recus).toContainEqual([{ type: "ouverture", dossier: PIXELIA, erreur: null }, APP]),
    );
    expect(onglets.actif()).toBe(URL_PIXELIA);

    dire({ type: "ouvrir", dossier: EMBRUN, url: "javascript:alert(1)" });
    await vi.waitFor(() =>
      expect(recus).toContainEqual([
        { type: "ouverture", dossier: EMBRUN, erreur: expect.stringContaining("http") },
        APP,
      ]),
    );
  });

  it("deux « Ouvrir » de suite n'ouvrent qu'un onglet", async () => {
    const { recus, dire } = await ouvrirPanneau();

    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });

    await vi.waitFor(() =>
      expect(recus.filter(([m]) => (m as { type: string }).type === "ouverture")).toHaveLength(2),
    );
    expect(onglets.urls()).toEqual([URL_PIXELIA]);
  });

  it("ferme l'onglet de la Candidature finie, et lui seul", async () => {
    await onglets.ouvrirALaMain(URL_PIXELIA);
    const { dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    dire({ type: "ouvrir", dossier: EMBRUN, url: URL_EMBRUN });

    dire({ type: "fermer", dossier: PIXELIA });

    await vi.waitFor(() => expect(onglets.urls()).toEqual([URL_PIXELIA, URL_EMBRUN]));
  });

  it("n'obéit qu'à la SPA : ni une autre origine, ni une autre fenêtre", async () => {
    const { recus, dire } = await ouvrirPanneau();
    const ordre = { type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA };

    dire(ordre, { origin: "https://evil.example.test" });
    dire(ordre, { origin: `${APP}.evil.example.test` });
    dire(ordre, { source: window });
    await new Promise((r) => setTimeout(r, 20));

    expect(onglets.urls()).toEqual([]);
    expect(recus).toEqual([]);
  });

  it.each([null, "ouvrir", {}, { type: "ouvrir" }, { type: "fermer", dossier: 3 }])(
    "ignore un message mal formé (%j)",
    async (message) => {
      const { recus, dire } = await ouvrirPanneau();

      dire(message);
      await new Promise((r) => setTimeout(r, 20));

      expect(recus).toEqual([]);
    },
  );

  it("si l'app ne se manifeste pas, dit quelle origine y régler, jusqu'à ce qu'elle réponde", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { dire } = await ouvrirPanneau();

    expect(aide()).toBe("");
    vi.advanceTimersByTime(10_000);
    expect(aide()).toContain("ORIGINES_EXTENSION");
    expect(aide()).toContain(fakeBrowser.runtime.getURL("/").replace(/\/$/, ""));

    dire({ type: "pret" });
    expect(aide()).toBe("");
  });

  it("ne dit rien si l'app s'est manifestée à temps", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const { dire } = await ouvrirPanneau();

    dire({ type: "pret" });
    vi.advanceTimersByTime(60_000);

    expect(aide()).toBe("");
  });
});
