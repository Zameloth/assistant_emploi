import { browser } from "wxt/browser";
import { defineBackground } from "wxt/utils/define-background";

/** `sidebar_action` de Firefox, absent des types de Chrome. */
type AvecBarreLaterale = { sidebarAction?: { open(): Promise<void> } };

/** L'arrière-plan n'ouvre que le panneau, au clic sur l'icône ; ce clic donne aussi `activeTab`
 * sur la page (ADR 0006), ce qu'un clic dans le panneau ne fait pas. L'ouverture doit rester dans
 * le geste : rien d'asynchrone avant elle. */
export default defineBackground(() => {
  browser.action.onClicked.addListener((onglet) => {
    const { sidebarAction } = browser as AvecBarreLaterale;
    if (sidebarAction) void sidebarAction.open();
    else void browser.sidePanel.open({ windowId: onglet.windowId });
  });
});
