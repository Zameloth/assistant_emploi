import { afterEach, beforeEach, expect, it, type Mock, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import arrierePlan from "../entrypoints/background";
import { prendreLecture } from "../src/lecture-demandee";

let menus: { create: Mock; removeAll: Mock; clic: (info: object, onglet: object) => void };

beforeEach(() => {
  fakeBrowser.reset();
  const ecouteurs: ((info: object, onglet: object) => void)[] = [];
  menus = {
    create: vi.fn(),
    removeAll: vi.fn().mockResolvedValue(undefined),
    clic: (info, onglet) => ecouteurs.forEach((ecouter) => ecouter(info, onglet)),
  };
  const onClicked = {
    addListener: (ecouter: (typeof ecouteurs)[number]) => ecouteurs.push(ecouter),
  };
  Object.assign(fakeBrowser, { contextMenus: { ...menus, onClicked } });
});
afterEach(() => void Reflect.deleteProperty(fakeBrowser, "sidebarAction"));

it("sous Chrome, un clic sur l'icône ouvre le panneau de la fenêtre", async () => {
  const ouvrir = vi.spyOn(fakeBrowser.sidePanel, "open").mockResolvedValue(undefined as never);
  arrierePlan.main();

  await fakeBrowser.action.onClicked.trigger({ id: 4, windowId: 2 } as never);

  expect(ouvrir).toHaveBeenCalledWith({ windowId: 2 });
});

it("sous Firefox, un clic sur l'icône ouvre la barre latérale", async () => {
  const ouvrir = vi.fn().mockResolvedValue(undefined);
  Object.assign(fakeBrowser, { sidebarAction: { open: ouvrir } });
  arrierePlan.main();

  await fakeBrowser.action.onClicked.trigger({ id: 4, windowId: 2 } as never);

  expect(ouvrir).toHaveBeenCalled();
});

it("ajoute « Lire cette Offre » au clic droit, sur les seules pages web", async () => {
  arrierePlan.main();
  await fakeBrowser.runtime.onInstalled.trigger({ reason: "update" } as never);

  expect(menus.removeAll).toHaveBeenCalled(); // une mise à jour ne le crée pas en double
  expect(menus.create).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({
      title: "Lire cette Offre",
      documentUrlPatterns: ["http://*/*", "https://*/*"],
    }),
  );
});

it("« Lire cette Offre » ouvre le panneau dans le geste, et lui demande la lecture", async () => {
  const ouvrir = vi.fn().mockResolvedValue(undefined);
  Object.assign(fakeBrowser, { sidebarAction: { open: ouvrir } });
  arrierePlan.main();
  const url = "https://embrun.example.com/offres/7";

  menus.clic({ menuItemId: "lire-cette-offre" }, { id: 4, windowId: 2, url });

  expect(ouvrir).toHaveBeenCalled(); // sans attendre
  await vi.waitFor(async () => expect(await prendreLecture(2)).toBe(url));
  expect(await prendreLecture(2)).toBeNull(); // une seule fois
});
