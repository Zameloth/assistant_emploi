import { readdirSync } from "node:fs";
import { expect, type Locator, type Page, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : trois Offres fictives évaluées attendent dans
// la pile (Pixelia en Alerte immédiate, puis Cobaltix, puis Ondalis). Chaque geste s'écrit
// après les 5 s du toast « Annuler ».
test.use({ viewport: { width: 390, height: 844 }, hasTouch: false });

const CANDIDATURES = ".e2e-depot/depot/clone/Candidatures";

async function swiper(page: Page, carte: Locator, dx: number) {
  const boite = await carte.boundingBox();
  if (!boite) throw new Error("carte invisible");
  const y = boite.y + 60;
  const x = boite.x + boite.width / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  for (let pas = 1; pas <= 10; pas++) await page.mouse.move(x + (dx * pas) / 10, y);
  await page.mouse.up();
}

async function fiche(page: Page, entreprise: string) {
  const tri = await (await page.request.get("/api/tri")).json();
  const toutes = [...tri.pile, ...tri.plus_tard];
  const id = toutes.find((o: { entreprise: string }) => o.entreprise === entreprise)?.id;
  return id;
}

test("les trois gestes du Tri écrivent la décision et le Label du live set", async ({ page }) => {
  test.setTimeout(60_000);
  await page.goto("/tri");
  const ids = {
    Pixelia: await fiche(page, "Pixelia"),
    Cobaltix: await fiche(page, "Cobaltix"),
    Ondalis: await fiche(page, "Ondalis"),
  };
  const lire = async (id: number) => (await page.request.get(`/api/offres/${id}`)).json();
  const toast = page.getByRole("status");

  // « Je postule » : swipe à droite.
  await swiper(page, page.getByRole("article", { name: /Pixelia/ }), 250);
  await expect(toast).toContainText("Je postule · Pixelia");
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(async () => (await lire(ids.Pixelia)).label)
    .toEqual({ valeur: "go", motif: null, note: null });
  expect((await lire(ids.Pixelia)).decision).toBe("postulee");
  expect(readdirSync(CANDIDATURES).some((d) => d.startsWith("Pixelia_"))).toBe(true);

  // « Pas intéressé » : swipe à gauche (Verdict « à condition que », sans motif demandé), puis
  // un motif ajouté depuis le toast.
  await swiper(page, page.getByRole("article", { name: /Cobaltix/ }), -250);
  await expect(toast).toContainText("Pas intéressé · Cobaltix");
  await toast.getByRole("button", { name: "Ajouter un motif" }).click();
  await page.getByText("Lieu", { exact: true }).click();
  await page.getByRole("button", { name: "Écarter" }).click();
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(async () => (await lire(ids.Cobaltix)).label)
    .toEqual({ valeur: "no_go", motif: "lieu", note: null });
  expect((await lire(ids.Cobaltix)).decision).toBe("ecartee");

  // « Je vois plus tard » : bouton seul, aucun Label ; l'Offre revient en fin de pile, puis
  // une seconde fois passe dans « Plus tard ».
  await page.getByRole("button", { name: "Je vois plus tard" }).click();
  await expect(toast).toContainText("Je vois plus tard · Ondalis");
  await expect(page.getByRole("article", { name: /Ondalis/ })).toBeVisible();
  await page.getByRole("button", { name: "Je vois plus tard" }).click();
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect.poll(async () => (await lire(ids.Ondalis)).decision).toBe("plus_tard");
  expect((await lire(ids.Ondalis)).label).toBeNull();

  await expect(page.getByText("La pile est vide.")).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Plus tard" }).getByRole("link", { name: /Ondalis/ }),
  ).toBeVisible();
});
