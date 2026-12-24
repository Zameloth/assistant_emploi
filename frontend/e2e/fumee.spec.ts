import { expect, test } from "@playwright/test";

test("la racine mène à l'onglet Tri et les quatre onglets sont là", async ({ page }) => {
  await page.goto("/");

  await expect(page).toHaveURL(/\/tri$/);
  await expect(page.getByRole("heading", { name: "Tri" })).toBeVisible();
  for (const nom of ["Tri", "Candidatures", "À confirmer", "Labels"]) {
    await expect(page.getByRole("link", { name: nom })).toBeVisible();
  }
});

test("une route profonde rechargée affiche la page", async ({ page }) => {
  await page.goto("/offres/123");
  await page.reload();

  await expect(page.getByRole("heading", { name: "Offre 123" })).toBeVisible();
});

test("sur téléphone la barre est en bas, sur PC elle est sur le côté", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/tri");
  const barre = page.getByRole("navigation", { name: "Onglets" });
  await expect(barre).toHaveAttribute("data-disposition", "bas");
  const boite = await barre.boundingBox();
  expect(boite!.y + boite!.height).toBeCloseTo(800, 0);

  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(barre).toHaveAttribute("data-disposition", "cote");
  expect((await barre.boundingBox())!.x).toBe(0);
});

test("le manifeste est installable en mode standalone, avec ses icônes", async ({
  page,
  request,
}) => {
  await page.goto("/tri");
  const href = await page.locator('link[rel="manifest"]').getAttribute("href");

  const manifeste = await (await request.get(href!)).json();

  expect(manifeste.display).toBe("standalone");
  for (const icone of manifeste.icons) {
    expect((await request.get(icone.src)).ok()).toBe(true);
  }
  await expect(page.locator('link[rel="apple-touch-icon"]')).toHaveCount(1);
});

test("un onglet cliqué change de page", async ({ page }) => {
  await page.goto("/tri");

  await page.getByRole("link", { name: "Labels" }).click();

  await expect(page).toHaveURL(/\/labels$/);
  await expect(page.getByRole("heading", { name: "Labels" })).toBeVisible();
});

test("le service worker s'installe et sert la page de repli hors ligne", async ({
  page,
  context,
}) => {
  await page.goto("/tri");
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  await page.reload(); // la page est alors contrôlée par le service worker

  await context.setOffline(true);
  await page.goto("/candidatures").catch(() => undefined);

  await expect(page.getByRole("heading", { name: "Hors ligne" })).toBeVisible();
});
