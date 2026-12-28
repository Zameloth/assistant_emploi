import { browser } from "wxt/browser";

/** L'origine de l'extension dans ce navigateur, à régler dans `ORIGINES_EXTENSION` côté app. */
export function origineDeLExtension(): string {
  return browser.runtime.getURL("/").replace(/\/$/, "");
}
