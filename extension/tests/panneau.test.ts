import { readFile } from "node:fs/promises";
import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import { enregistrerAdresseApp } from "../src/adresse-app";
import { demanderLecture } from "../src/lecture-demandee";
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

/** Ce que `executeScript` rend dans chaque cadre lu : le script de lecture n'y tourne pas (c'est
 * `tests/test_extension_lecture.py`, dans un vrai navigateur). */
const cadreLu = (url: string, iframes: { url: string; visible: boolean }[] = []) => ({
  url,
  titre: `Titre de ${url}`,
  visible: true,
  champs: [{ libelle: `Champ de ${url}` }],
  iframes,
});
let executeScript: Mock<(injection: any) => Promise<unknown>>;
/** Les cadres lisibles de la page, le principal n'étant pas forcément rendu le premier. */
function lisibles(...cadres: (object | null)[]) {
  executeScript.mockResolvedValue(
    cadres.map((result, frameId) => ({ frameId, documentId: `${frameId}`, result })).reverse(),
  );
}
const visible = (url: string) => ({ url, visible: true });

const affichee = (dossier: string | null) => [{ type: "onglet", dossier }, APP];
const page = (url: string | null) => [{ type: "page", url }, APP];

beforeEach(async () => {
  vi.restoreAllMocks();
  fakeBrowser.reset();
  onglets = installerFauxOnglets();
  executeScript = vi.fn().mockRejectedValue(new Error("Missing host permission for the tab"));
  Object.assign(fakeBrowser, { scripting: { executeScript } });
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
    await vi.waitFor(() => expect(recus).toEqual([page(null), affichee(null)]));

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
    await vi.waitFor(() => expect(recus).toHaveLength(2));

    const id = (await onglets.ouvrirALaMain("https://example.com/", 2)).id;
    await onglets.naviguer(id, "https://example.com/suite");
    await new Promise((r) => setTimeout(r, 20));

    expect(recus).toHaveLength(2);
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

describe("« Lire cette page »", () => {
  const ICONE = expect.stringContaining("icône");
  /** L'onglet de Pixelia est ouvert, puis la SPA demande `type`. */
  async function demander(type: "lire" | "enregistrer") {
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    dire({ type, dossier: PIXELIA });
    return reponse(recus);
  }
  async function reponse(recus: [unknown, string][]) {
    const lus = () =>
      recus.filter(([m]) => /^(lecture|instantane)$/.test((m as { type: string }).type));
    await vi.waitFor(() => expect(lus()).toHaveLength(1));
    expect(lus()[0]![1]).toBe(APP);
    return lus()[0]![0];
  }

  it("lit l'onglet de la Candidature et ses cadres, le principal d'abord", async () => {
    const cadre = "https://boards.greenhouse.io/embed";
    lisibles(cadreLu(URL_PIXELIA, [visible(cadre)]), cadreLu(cadre));

    expect(await demander("lire")).toEqual({
      type: "lecture",
      dossier: PIXELIA,
      erreur: null,
      lecture: {
        page: {
          url: URL_PIXELIA,
          titre: `Titre de ${URL_PIXELIA}`,
          champs: [{ libelle: `Champ de ${URL_PIXELIA}` }, { libelle: `Champ de ${cadre}` }],
        },
        repli: null,
        cadres_ignores: [],
      },
    });
    expect(executeScript).toHaveBeenCalledWith(
      expect.objectContaining({
        target: { tabId: onglets.id(URL_PIXELIA), allFrames: true },
        files: ["/lecture.js"],
      }),
    );
    expect(executeScript.mock.calls[0]![0].world ?? "ISOLATED").toBe("ISOLATED");
  });

  it("lit l'onglet de la Candidature même s'il n'est pas affiché", async () => {
    lisibles(cadreLu(URL_PIXELIA));
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    dire({ type: "ouvrir", dossier: EMBRUN, url: URL_EMBRUN });
    dire({ type: "lire", dossier: PIXELIA });

    expect(await reponse(recus)).toMatchObject({ lecture: { repli: null } });
    expect(executeScript.mock.calls[0]![0].target.tabId).toBe(onglets.id(URL_PIXELIA));
  });

  it("sans onglet de la Candidature, lit l'onglet actif et le signale", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    lisibles(cadreLu(URL_EMBRUN));
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "lire", dossier: PIXELIA });

    expect(await reponse(recus)).toMatchObject({
      lecture: {
        page: { url: URL_EMBRUN },
        repli: "Onglet actif lu : aucun onglet n'a été ouvert pour cette Candidature.",
      },
    });
  });

  it("l'onglet de la Candidature fermé, lit l'onglet actif et le signale", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    lisibles(cadreLu(URL_EMBRUN));
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    await vi.waitFor(() => expect(onglets.actif()).toBe(URL_PIXELIA));
    onglets.fermerALaMain(onglets.id(URL_PIXELIA));
    await onglets.activer(onglets.id(URL_EMBRUN));
    dire({ type: "lire", dossier: PIXELIA });

    expect(await reponse(recus)).toMatchObject({
      lecture: { repli: "Onglet actif lu : l'onglet de cette Candidature est fermé." },
    });
  });

  it.each([
    ["une iframe d'une autre origine non lue", [visible("https://a.example/f")], [], ["a.example"]],
    [
      "une seule fois par hôte",
      [visible("https://a.example/1"), visible("https://a.example/2")],
      [],
      ["a.example"],
    ],
    ["ni une iframe cachée", [{ url: "https://pisteur.example/", visible: false }], [], []],
    ["ni une iframe sans adresse web", [visible(""), visible("about:blank")], [], []],
    [
      "ni une iframe lue après une redirection",
      [visible("https://boards.greenhouse.io/embed")],
      ["https://job-boards.greenhouse.io/embed"],
      [],
    ],
    [
      "celle qui manque, malgré un widget écrit par la page, à l'adresse de celle-ci",
      [visible("https://boards.greenhouse.io/embed"), { url: "", visible: false }],
      [URL_EMBRUN],
      ["boards.greenhouse.io"],
    ],
    [
      "celle qui manque, malgré une iframe cachée lue",
      [visible("https://a.example/f"), { url: `${URL_EMBRUN}/cache`, visible: false }],
      [`${URL_EMBRUN}/cache`],
      ["a.example"],
    ],
  ])("signale %s", async (_, iframes, lues, ignores) => {
    lisibles(cadreLu(URL_PIXELIA, iframes), ...lues.map((url) => cadreLu(url)));

    expect(await demander("lire")).toMatchObject({ lecture: { cadres_ignores: ignores } });
  });

  it("sans accès à la page, demande de cliquer sur l'icône", async () => {
    expect(await demander("lire")).toEqual({
      type: "lecture",
      dossier: PIXELIA,
      erreur: ICONE,
      lecture: null,
    });
  });

  it("de même quand seule une iframe autorisée est lisible (Firefox)", async () => {
    executeScript.mockResolvedValue([{ frameId: 4, result: cadreLu("https://a.example/f") }]);

    expect(await demander("lire")).toMatchObject({ erreur: ICONE, lecture: null });
  });

  it("refuse un onglet qui n'affiche pas de page web", async () => {
    await onglets.ouvrirALaMain("about:addons");
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "lire", dossier: PIXELIA });

    expect(await reponse(recus)).toMatchObject({ erreur: expect.stringContaining("page web") });
    expect(executeScript).not.toHaveBeenCalled();
  });

  it("une page qui ne répond pas ne bloque pas les gestes suivants", async () => {
    executeScript.mockReturnValue(new Promise(() => {}));
    const { dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url: URL_PIXELIA });
    dire({ type: "lire", dossier: PIXELIA });
    dire({ type: "ouvrir", dossier: EMBRUN, url: URL_EMBRUN });

    await vi.waitFor(() => expect(onglets.actif()).toBe(URL_EMBRUN));
  });

  it("« Enregistrer cette page » donne le DOM de chaque cadre lu, et ceux qui manquent", async () => {
    const page = { url: URL_PIXELIA, html: "<html>page</html>" };
    const cadre = { url: "https://a.example/f", html: "<html>cadre</html>" };
    lisibles(
      { ...page, iframes: [visible(cadre.url), visible("https://b.example/g")] },
      { ...cadre, iframes: [] },
    );

    expect(await demander("enregistrer")).toEqual({
      type: "instantane",
      dossier: PIXELIA,
      erreur: null,
      instantane: { cadres: [page, cadre], repli: null, cadres_ignores: ["b.example"] },
    });
    expect(executeScript.mock.calls[0]![0].files).toEqual(["/instantane.js"]);
  });
});

describe("« Lire cette Offre »", () => {
  const OFFRE = { url: URL_EMBRUN, json_ld: ['{"@type":"JobPosting"}'], description: null };

  /** L'onglet d'Embrun est affiché, puis la SPA demande de lire l'Offre de `url`. */
  async function lireOffre(url = URL_EMBRUN) {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "lire_offre", url });
    await vi.waitFor(() => expect(recus).toHaveLength(1));
    expect(recus[0]![1]).toBe(APP);
    return recus[0]![0];
  }

  it("dit à la SPA l'adresse de l'onglet affiché, et la suit quand il navigue", async () => {
    const { id } = await onglets.ouvrirALaMain(URL_EMBRUN);
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toEqual([page(URL_EMBRUN), affichee(null)]));

    await onglets.naviguer(id, URL_PIXELIA);
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(page(URL_PIXELIA)));
    expect(recus).toHaveLength(3); // la Candidature n'est pas redite : l'écran reste

    await onglets.ouvrirALaMain("about:addons");
    await vi.waitFor(() => expect(recus.slice(3)).toEqual([page(null), affichee(null)]));
  });

  it("ne suit pas un onglet qui navigue sans être affiché", async () => {
    const { id } = await onglets.ouvrirALaMain(URL_EMBRUN);
    await onglets.ouvrirALaMain(URL_PIXELIA);
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toHaveLength(2));

    await onglets.naviguer(id, "https://example.com/");
    await new Promise((r) => setTimeout(r, 20));

    expect(recus).toHaveLength(2);
  });

  it("sans geste, ne lit rien", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toHaveLength(2));

    expect(executeScript).not.toHaveBeenCalled();
  });

  it("lit la page principale de l'onglet affiché", async () => {
    lisibles(OFFRE);

    expect(await lireOffre()).toEqual({
      type: "offre_lue",
      url: URL_EMBRUN,
      erreur: null,
      offre: OFFRE,
    });
    expect(executeScript).toHaveBeenCalledWith(
      expect.objectContaining({
        target: { tabId: onglets.id(URL_EMBRUN), allFrames: false },
        files: ["/offre.js"],
      }),
    );
  });

  it("refuse de lire une autre page que celle proposée", async () => {
    expect(await lireOffre(URL_PIXELIA)).toEqual({
      type: "offre_lue",
      url: URL_PIXELIA,
      erreur: expect.stringContaining("a changé"),
      offre: null,
    });
    expect(executeScript).not.toHaveBeenCalled();
  });

  it("sans accès à la page, demande de cliquer sur l'icône", async () => {
    expect(await lireOffre()).toMatchObject({
      erreur: expect.stringContaining("icône"),
      offre: null,
    });
  });
});

describe("« Lire cette Offre » au clic droit", () => {
  const demande = [{ type: "lecture_demandee", url: URL_EMBRUN }, APP];

  it("attend que l'app soit prête quand le clic a ouvert le panneau, et ne sert qu'une fois", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    await demanderLecture(URL_EMBRUN, 1);
    const { recus, dire } = await ouvrirPanneau();
    await new Promise((r) => setTimeout(r, 20));
    expect(recus).toEqual([]);

    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(demande));
    expect(recus.at(-2)).toEqual(page(URL_EMBRUN));

    dire({ type: "pret" });
    await new Promise((r) => setTimeout(r, 20));
    expect(recus.filter(([m]) => (m as { type: string }).type === "lecture_demandee")).toHaveLength(
      1,
    );
  });

  it("arrive au panneau déjà ouvert, dans la seule fenêtre du clic", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await vi.waitFor(() => expect(recus).toHaveLength(2));

    await demanderLecture(URL_EMBRUN, 2);
    await new Promise((r) => setTimeout(r, 20));
    expect(recus).toHaveLength(2);

    await demanderLecture(URL_EMBRUN, 1);
    await vi.waitFor(() => expect(recus.at(-1)).toEqual(demande));
  });

  it("une demande trop ancienne est oubliée", async () => {
    await onglets.ouvrirALaMain(URL_EMBRUN);
    const horloge = vi.spyOn(Date, "now").mockReturnValue(Date.now() - 120_000);
    await demanderLecture(URL_EMBRUN, 1);
    horloge.mockRestore();
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "pret" });
    await new Promise((r) => setTimeout(r, 20));

    expect(recus).toEqual([page(URL_EMBRUN), affichee(null)]);
  });
});

describe("« Pré-remplir »", () => {
  const CHAMPS = [{ index: 0, identifiant: "first_name" }];
  const INTEGRE = "https://job-boards.greenhouse.io/embed/job_app?for=pixelia";

  /** Les cadres de la page, et ce que le script de remplissage y répond. */
  function installer(...cadres: ReturnType<typeof cadreLu>[]) {
    executeScript.mockImplementation(async ({ files, args }) => {
      if (files?.[0] === "/lecture.js")
        return cadres.map((result, frameId) => ({ frameId, result }));
      if (files) return [{ frameId: 0, result: true }];
      return [{ frameId: 0, result: { rendu: args[0] === "inventorier" ? CHAMPS : null } }];
    });
  }
  /** Les fichiers injectés, avec le cadre visé. */
  const injectes = () =>
    executeScript.mock.calls.flatMap(([{ files, target }]) => (files ? [[files[0], target]] : []));
  /** Les fonctions du script de remplissage appelées, dans l'ordre. */
  const appels = () => executeScript.mock.calls.flatMap(([{ args }]) => (args ? [args] : []));
  const deType = (recus: [unknown, string][], type: string) =>
    recus.map(([m]) => m as { type: string }).filter((m) => m.type === type);

  async function inventorier(url = URL_PIXELIA) {
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "ouvrir", dossier: PIXELIA, url });
    dire({ type: "inventorier", dossier: PIXELIA });
    await vi.waitFor(() => expect(deType(recus, "inventaire")).toHaveLength(1));
    return { recus, dire, inventaire: deType(recus, "inventaire")[0] };
  }

  it("inventorie le formulaire d'un ATS de la liste blanche, dans son seul cadre", async () => {
    installer(cadreLu(URL_PIXELIA), cadreLu("https://a.example/f"));

    expect((await inventorier()).inventaire).toEqual({
      type: "inventaire",
      dossier: PIXELIA,
      erreur: null,
      inventaire: { page: URL_PIXELIA, cadre: URL_PIXELIA, champs: CHAMPS, repli: null },
    });
    const tabId = onglets.id(URL_PIXELIA);
    expect(injectes()).toEqual([
      ["/lecture.js", { tabId, allFrames: true }],
      ["/remplissage.js", { tabId, frameIds: [0] }],
    ]);
    // Les saisies de l'utilisateur sont retenues avant que l'analyse du CV ne les écrase.
    expect(appels()).toEqual([
      ["inventorier", []],
      ["memoriser", []],
    ]);
  });

  it("remplit le formulaire intégré à un site carrière, pas la page", async () => {
    installer(cadreLu(URL_EMBRUN, [visible(INTEGRE)]), cadreLu(INTEGRE));

    expect((await inventorier(URL_EMBRUN)).inventaire).toMatchObject({
      inventaire: { page: URL_EMBRUN, cadre: INTEGRE },
    });
    expect(injectes()[1]).toEqual([
      "/remplissage.js",
      { tabId: onglets.id(URL_EMBRUN), frameIds: [1] },
    ]);
  });

  it.each([
    ["https://www.linkedin.com/jobs/view/4000000001/apply/", "LinkedIn"],
    ["https://fr.indeed.com/viewjob?jk=abc", "Indeed"],
    ["https://www.hellowork.com/fr-fr/emplois/1.html", "HelloWork"],
    ["https://jobs.smartrecruiters.com/pixelia/1", "Ashby et Lever"],
    ["https://boards.greenhouse.io.exemple.test/pixelia", "Greenhouse"],
    ["http://boards.greenhouse.io/pixelia/jobs/4000001", "Greenhouse"],
  ])("n'injecte aucun script d'écriture sur %s", async (url, cite) => {
    installer(cadreLu(url));
    const { recus, dire, inventaire } = await inventorier(url);

    expect(inventaire).toMatchObject({
      erreur: expect.stringMatching(new RegExp(`${cite}.*vue Envoi`)),
      inventaire: null,
    });
    dire({
      type: "remplir",
      dossier: PIXELIA,
      plan: { fichiers: [], attente: 0, consignes: [{ index: 0, valeur: "Camille" }] },
    });
    await vi.waitFor(() => expect(deType(recus, "remplissage")).toHaveLength(1));
    expect(deType(recus, "remplissage")[0]).toMatchObject({
      erreur: expect.any(String),
      champs: null,
    });
    dire({ type: "marquer", dossier: PIXELIA, etats: [{ index: 0, etat: "rempli" }] });
    await new Promise((r) => setTimeout(r, 20));

    expect(injectes().map(([fichier]) => fichier)).toEqual(["/lecture.js"]);
    expect(appels()).toEqual([]);
  });

  it("n'écrit pas non plus dans un formulaire Greenhouse que LinkedIn intégrerait", async () => {
    const linkedin = "https://www.linkedin.com/jobs/view/4000000001/";
    installer(cadreLu(linkedin, [visible(INTEGRE)]), cadreLu(INTEGRE));

    expect((await inventorier(linkedin)).inventaire).toMatchObject({
      erreur: expect.stringContaining("LinkedIn"),
    });
    expect(injectes()).toHaveLength(1);
  });

  it("un formulaire intégré illisible renvoie aux réglages de l'extension", async () => {
    installer(cadreLu(URL_EMBRUN, [visible(INTEGRE)]));

    expect((await inventorier(URL_EMBRUN)).inventaire).toMatchObject({
      erreur: expect.stringContaining("réglages de l'extension"),
    });
  });

  it("joint les fichiers, attend leur analyse, rétablit les saisies, puis saisit", async () => {
    installer(cadreLu(URL_PIXELIA));
    const { recus, dire } = await inventorier();
    executeScript.mockClear();

    dire({
      type: "remplir",
      dossier: PIXELIA,
      plan: {
        fichiers: [{ index: 4, nom: "CV.pdf", contenu: "JVBERg==" }],
        attente: 0.05,
        consignes: [{ index: 0, valeur: "Camille" }],
      },
    });

    await vi.waitFor(() => expect(appels()).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 20));
    expect(appels()).toEqual([["joindre", [4, "CV.pdf", "JVBERg=="]]]);
    await vi.waitFor(() =>
      expect(deType(recus, "remplissage")).toEqual([
        { type: "remplissage", dossier: PIXELIA, erreur: null, champs: CHAMPS },
      ]),
    );
    expect(appels().slice(1)).toEqual([
      ["restaurer", []],
      ["remplir", [0, "Camille"]],
      ["inventorier", []],
    ]);

    dire({ type: "marquer", dossier: PIXELIA, etats: [{ index: 0, etat: "rempli" }] });
    await vi.waitFor(() =>
      expect(appels().at(-1)).toEqual(["marquer", [[{ index: 0, etat: "rempli" }]]]),
    );
  });

  it("une page rechargée entre deux étapes n'est pas remplie, et le panneau le dit", async () => {
    installer(cadreLu(URL_PIXELIA));
    const { recus, dire } = await inventorier();
    executeScript.mockResolvedValue([{ frameId: 0, result: null }]);

    dire({
      type: "remplir",
      dossier: PIXELIA,
      plan: { fichiers: [], attente: 0, consignes: [] },
    });

    await vi.waitFor(() =>
      expect(deType(recus, "remplissage")).toEqual([
        {
          type: "remplissage",
          dossier: PIXELIA,
          erreur: expect.stringContaining("recommencez"),
          champs: null,
        },
      ]),
    );
  });

  it("signale que c'est l'onglet actif qui est rempli", async () => {
    await onglets.ouvrirALaMain(URL_PIXELIA);
    installer(cadreLu(URL_PIXELIA));
    const { recus, dire } = await ouvrirPanneau();
    dire({ type: "inventorier", dossier: PIXELIA });

    await vi.waitFor(() =>
      expect(deType(recus, "inventaire")[0]).toMatchObject({
        inventaire: {
          repli: "Onglet actif rempli : aucun onglet n'a été ouvert pour cette Candidature.",
        },
      }),
    );
  });

  it.each([
    { type: "remplir", dossier: PIXELIA },
    { type: "remplir", dossier: PIXELIA, plan: { fichiers: [{}], attente: 0, consignes: [] } },
    { type: "remplir", dossier: PIXELIA, plan: { fichiers: [], attente: "1", consignes: [] } },
    { type: "marquer", dossier: PIXELIA, etats: [{ index: "0" }] },
  ])("ignore un ordre mal formé (%j)", async (ordre) => {
    installer(cadreLu(URL_PIXELIA));
    const { recus, dire } = await inventorier();
    const avant = appels().length;

    dire(ordre);
    await new Promise((r) => setTimeout(r, 20));

    expect(deType(recus, "remplissage")).toEqual([]);
    expect(appels()).toHaveLength(avant);
  });
});
