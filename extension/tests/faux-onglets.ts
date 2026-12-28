/** Les onglets d'un navigateur, avec ce que `fakeBrowser` ne rend pas fidèlement : un onglet
 * inconnu fait échouer `update` et `remove`, et l'activation prévient les panneaux. */
import { vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";

type Onglet = { id: number; url: string; windowId: number; active: boolean };

const FENETRE_DU_PANNEAU = 1;

export function installerFauxOnglets() {
  let onglets: Onglet[] = [];
  let suivant = 1;
  const fenetresDevant: number[] = [];

  const trouver = (id: number) => {
    const onglet = onglets.find((o) => o.id === id);
    if (!onglet) throw new Error(`No tab with id: ${id}.`);
    return onglet;
  };
  const activer = async (id: number) => {
    const onglet = trouver(id);
    for (const o of onglets) if (o.windowId === onglet.windowId) o.active = o.id === id;
    await fakeBrowser.tabs.onActivated.trigger({ tabId: id, windowId: onglet.windowId });
    return onglet;
  };
  const creer = async (url: string, windowId = FENETRE_DU_PANNEAU) => {
    const id = suivant++;
    onglets.push({ id, url, windowId, active: false });
    return { ...(await activer(id)) };
  };

  vi.spyOn(fakeBrowser.tabs, "create").mockImplementation((async (p: { url: string }) =>
    creer(p.url)) as never);
  vi.spyOn(fakeBrowser.tabs, "get").mockImplementation((async (id: number) => ({
    ...trouver(id),
  })) as never);
  vi.spyOn(fakeBrowser.tabs, "update").mockImplementation((async (id: number) =>
    activer(id)) as never);
  vi.spyOn(fakeBrowser.tabs, "remove").mockImplementation((async (id: number) => {
    trouver(id);
    onglets = onglets.filter((o) => o.id !== id);
  }) as never);
  vi.spyOn(fakeBrowser.tabs, "query").mockImplementation((async () =>
    onglets.filter((o) => o.active && o.windowId === FENETRE_DU_PANNEAU)) as never);
  vi.spyOn(fakeBrowser.windows, "getCurrent").mockImplementation((async () => ({
    id: FENETRE_DU_PANNEAU,
  })) as never);
  vi.spyOn(fakeBrowser.windows, "update").mockImplementation((async (id: number) => {
    fenetresDevant.push(id);
  }) as never);

  return {
    /** L'utilisateur ouvre un onglet à la main. */
    ouvrirALaMain: creer,
    /** L'utilisateur passe sur un onglet, ou le ferme. */
    activer,
    fermerALaMain(id: number) {
      onglets = onglets.filter((o) => o.id !== id);
    },
    async naviguer(id: number, url: string) {
      const onglet = trouver(id);
      onglet.url = url;
      await fakeBrowser.tabs.onUpdated.trigger(id, { url }, { ...onglet } as never);
    },
    deplacer(id: number, windowId: number) {
      trouver(id).windowId = windowId;
    },
    urls: () => onglets.map((o) => o.url),
    actif: () => onglets.find((o) => o.active && o.windowId === FENETRE_DU_PANNEAU)?.url,
    id: (url: string) => onglets.find((o) => o.url === url)!.id,
    fenetresDevant,
  };
}
