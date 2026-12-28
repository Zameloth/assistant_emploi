import { beforeEach, describe, expect, it, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import { candidatureDeLOngletActif, fermerOnglet, ouvrirOnglet } from "../src/onglets";
import { installerFauxOnglets } from "./faux-onglets";

const PIXELIA = "Pixelia_2026-12-03";
const EMBRUN = "Embrun_2026-12-04";
const URL_PIXELIA = "https://boards.greenhouse.io/pixelia/jobs/4000001";
const URL_EMBRUN = "https://embrun.example.com/offres/7";
const URL_A_LA_MAIN = "https://example.com/";

let onglets: ReturnType<typeof installerFauxOnglets>;

beforeEach(() => {
  vi.restoreAllMocks();
  fakeBrowser.reset();
  onglets = installerFauxOnglets();
});

describe("l'onglet de la Candidature", () => {
  it("s'ouvre sur l'Offre et retient sa Candidature", async () => {
    await onglets.ouvrirALaMain(URL_A_LA_MAIN);

    await ouvrirOnglet(PIXELIA, URL_PIXELIA);

    expect(onglets.actif()).toBe(URL_PIXELIA);
    expect(await candidatureDeLOngletActif()).toBe(PIXELIA);
  });

  it("rouvrir le remet devant, sans en créer un autre, même après une navigation dedans", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);
    const id = onglets.id(URL_PIXELIA);
    await onglets.naviguer(id, "https://boards.greenhouse.io/connexion");
    onglets.deplacer(id, 2);
    await ouvrirOnglet(EMBRUN, URL_EMBRUN);

    await ouvrirOnglet(PIXELIA, URL_PIXELIA);

    expect(onglets.urls()).toEqual(["https://boards.greenhouse.io/connexion", URL_EMBRUN]);
    expect(onglets.fenetresDevant).toEqual([2]);
  });

  it("fermé à la main, il se rouvre dans un nouvel onglet", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);
    onglets.fermerALaMain(onglets.id(URL_PIXELIA));

    await ouvrirOnglet(PIXELIA, URL_PIXELIA);

    expect(onglets.urls()).toEqual([URL_PIXELIA]);
    expect(await candidatureDeLOngletActif()).toBe(PIXELIA);
  });

  it("encore ouvert mais impossible à remettre devant, il n'est pas ouvert une seconde fois", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);
    vi.mocked(fakeBrowser.tabs.update).mockRejectedValueOnce(
      new Error("Tabs cannot be edited right now"),
    );

    await expect(ouvrirOnglet(PIXELIA, URL_PIXELIA)).rejects.toThrow("right now");

    expect(onglets.urls()).toEqual([URL_PIXELIA]);
  });

  it("se ferme, et lui seul : ni l'onglet d'une autre, ni le même lien ouvert à la main", async () => {
    await onglets.ouvrirALaMain(URL_PIXELIA);
    await ouvrirOnglet(EMBRUN, URL_EMBRUN);
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);

    await fermerOnglet(PIXELIA);

    expect(onglets.urls()).toEqual([URL_PIXELIA, URL_EMBRUN]);
  });

  it("une Candidature sans onglet de l'extension ne ferme rien", async () => {
    await onglets.ouvrirALaMain(URL_PIXELIA);

    await fermerOnglet(PIXELIA);

    expect(onglets.urls()).toEqual([URL_PIXELIA]);
  });

  it("déjà fermé à la main, sa fermeture n'est pas une erreur", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);
    onglets.fermerALaMain(onglets.id(URL_PIXELIA));

    await expect(fermerOnglet(PIXELIA)).resolves.toBeUndefined();
  });

  it("n'est lié à aucune Candidature quand il est ouvert à la main", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);
    await onglets.ouvrirALaMain(URL_A_LA_MAIN);

    expect(await candidatureDeLOngletActif()).toBeNull();
  });

  it("ne garde pas son lien après un redémarrage, où son identifiant peut servir à un autre", async () => {
    await ouvrirOnglet(PIXELIA, URL_PIXELIA);

    await fakeBrowser.storage.session.clear(); // ce que fait le navigateur en se fermant
    await fermerOnglet(PIXELIA);

    expect(onglets.urls()).toEqual([URL_PIXELIA]);
  });

  it.each(["javascript:alert(1)", "file:///etc/passwd", "about:config", "", "pas une url"])(
    "refuse d'ouvrir « %s »",
    async (url) => {
      await expect(ouvrirOnglet(PIXELIA, url)).rejects.toThrow("http");

      expect(onglets.urls()).toEqual([]);
    },
  );
});
