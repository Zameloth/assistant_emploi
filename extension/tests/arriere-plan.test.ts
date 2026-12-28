import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import arrierePlan from "../entrypoints/background";

beforeEach(() => fakeBrowser.reset());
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
