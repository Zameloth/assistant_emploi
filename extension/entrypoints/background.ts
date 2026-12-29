import { browser } from "wxt/browser";
import { defineBackground } from "wxt/utils/define-background";
import { demanderLecture } from "../src/lecture-demandee";

/** `sidebar_action` de Firefox, absent des types de Chrome. */
type AvecBarreLaterale = { sidebarAction?: { open(): Promise<void> } };

const LIRE_CETTE_OFFRE = "lire-cette-offre";

function ouvrirPanneau(windowId: number) {
  const { sidebarAction } = browser as AvecBarreLaterale;
  if (sidebarAction) void sidebarAction.open();
  else void browser.sidePanel.open({ windowId });
}

/** L'arrière-plan ouvre le panneau, au clic sur l'icône ou sur « Lire cette Offre » dans le menu du
 * clic droit ; ces deux clics donnent aussi `activeTab` sur la page (ADR 0006), ce qu'un clic dans
 * le panneau ne fait pas. L'ouverture doit rester dans le geste : rien d'asynchrone avant elle. */
export default defineBackground(() => {
  browser.action.onClicked.addListener((onglet) => ouvrirPanneau(onglet.windowId));

  // Le navigateur garde le menu : il se crée à l'installation et à chaque mise à jour.
  browser.runtime.onInstalled.addListener(async () => {
    await browser.contextMenus.removeAll();
    browser.contextMenus.create({
      id: LIRE_CETTE_OFFRE,
      title: "Lire cette Offre",
      contexts: ["page", "selection", "link", "image"],
      documentUrlPatterns: ["http://*/*", "https://*/*"],
    });
  });
  browser.contextMenus.onClicked.addListener(({ menuItemId }, onglet) => {
    if (menuItemId !== LIRE_CETTE_OFFRE || onglet?.url === undefined) return;
    ouvrirPanneau(onglet.windowId);
    void demanderLecture(onglet.url, onglet.windowId);
  });
});
