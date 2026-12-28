import { readFile } from "node:fs/promises";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fakeBrowser } from "wxt/testing/fake-browser";
import { lireAdresseApp } from "../src/adresse-app";
import { MOTIFS_LISTE_BLANCHE } from "../src/liste-blanche";

/** La page d'options telle que l'utilisateur la voit : son HTML, puis son script. */
async function ouvrirOptions() {
  const html = await readFile("entrypoints/options/index.html", "utf-8");
  document.body.innerHTML = new DOMParser().parseFromString(html, "text/html").body.innerHTML;
  vi.resetModules();
  await import("../entrypoints/options/main");
  const champ = document.querySelector<HTMLInputElement>("input")!;
  const etat = document.querySelector("[role=status]")!;
  return {
    champ,
    etat,
    enregistrer(saisie: string) {
      champ.value = saisie;
      document.querySelector("form")!.requestSubmit();
    },
  };
}

describe("la page d'options", () => {
  beforeEach(() => fakeBrowser.reset());

  it("n'a pas d'adresse au départ", async () => {
    const { champ } = await ouvrirOptions();

    expect(champ.value).toBe("");
    expect(await lireAdresseApp()).toBeNull();
  });

  it("montre l'origine de l'extension, à recopier dans la configuration de l'app", async () => {
    await ouvrirOptions();

    expect(document.querySelector("#origine-extension")!.textContent).toBe(
      fakeBrowser.runtime.getURL("/" as never).replace(/\/$/, ""),
    );
  });

  it.each([
    ["https://assistant.exemple.ts.net", "https://assistant.exemple.ts.net"],
    ["  https://assistant.exemple.ts.net/candidatures?x=1 ", "https://assistant.exemple.ts.net"],
    ["https://assistant.exemple.ts.net:8443/", "https://assistant.exemple.ts.net:8443"],
    ["http://localhost:8000", "http://localhost:8000"],
    ["http://127.0.0.1:8000", "http://127.0.0.1:8000"],
  ])("garde l'origine de %s", async (saisie, origine) => {
    const { champ, etat, enregistrer } = await ouvrirOptions();

    enregistrer(saisie);

    await vi.waitFor(() => expect(etat.textContent).toBe("Adresse enregistrée."));
    expect(champ.value).toBe(origine);
    expect(await lireAdresseApp()).toBe(origine);
  });

  it("réaffiche l'adresse enregistrée", async () => {
    const premiere = await ouvrirOptions();
    premiere.enregistrer("https://assistant.exemple.ts.net");
    await vi.waitFor(() => expect(premiere.etat.textContent).not.toBe(""));

    const { champ } = await ouvrirOptions();

    await vi.waitFor(() => expect(champ.value).toBe("https://assistant.exemple.ts.net"));
  });

  it.each([
    "",
    "assistant",
    "http://assistant.exemple.ts.net",
    "javascript:alert(1)",
    "https://moi:secret@example.com",
  ])("refuse « %s » et garde l'adresse d'avant", async (saisie) => {
    const { etat, enregistrer } = await ouvrirOptions();
    enregistrer("https://assistant.exemple.ts.net");
    await vi.waitFor(() => expect(etat.textContent).toBe("Adresse enregistrée."));

    enregistrer(saisie);

    await vi.waitFor(() => expect(etat.textContent).toMatch(/^Adresse refusée/));
    expect(await lireAdresseApp()).toBe("https://assistant.exemple.ts.net");
  });

  it.each([
    [true, "Lecture autorisée."],
    [false, "Lecture non autorisée."],
  ])(
    "demande l'accès aux formulaires intégrés de la liste blanche (accordé : %s)",
    async (accord, message) => {
      const request = vi.fn().mockResolvedValue(accord);
      Object.assign(fakeBrowser, { permissions: { request } });
      const { etat } = await ouvrirOptions();

      document.querySelector<HTMLButtonElement>("#autoriser")!.click();

      expect(request).toHaveBeenCalledWith({ origins: MOTIFS_LISTE_BLANCHE }); // dans le geste
      await vi.waitFor(() => expect(etat.textContent).toBe(message));
    },
  );
});
