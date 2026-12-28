import { expect, type Page, test } from "@playwright/test";
import type { components } from "../src/api/schema";

// `vite preview` ne sert pas l'API : on la simule au niveau du navigateur, avec les formes de
// réponse de `/api/candidatures` (les contrats sont testés côté Python).
type Candidature = components["schemas"]["CandidatureDuPipeline"];

const carte = (dossier: string, etat: Candidature["etat"], entreprise: string): Candidature => ({
  dossier,
  etat,
  entreprise,
  intitule: "Data Analyst",
  url: null,
  creee_le: "2026-11-01",
  envoyee_le: null,
  source_envoi: null,
  importee: false,
  suggestions_en_attente: [],
  a_relire: false,
  ouvert: true,
});

async function simulerApi(page: Page) {
  let candidatures: Candidature[] = [
    carte("Brumeval_2026-11-01", "envoyee", "Brumeval"),
    carte("Cobaltix_2026-11-20", "en_preparation", "Cobaltix"),
    carte("Dunalis_2026-10-01", "refusee", "Dunalis"),
  ];
  candidatures[0].suggestions_en_attente = [{ id: 7, type: "relance" }];
  const creations: unknown[] = [];
  await page.route("**/api/candidatures**", async (route) => {
    const requete = route.request();
    const chemin = new URL(requete.url()).pathname;
    if (requete.method() === "POST") {
      creations.push(requete.postDataJSON());
      candidatures = [...candidatures, carte("Pixelia_2026-12-03", "en_preparation", "Pixelia")];
      return route.fulfill({
        status: 201,
        json: { dossier: "Pixelia_2026-12-03", offre_id: 9 },
      });
    }
    const une = /^\/api\/candidatures\/([^/]+)$/.exec(chemin);
    if (une) {
      const trouvee = candidatures.find((c) => c.dossier === decodeURIComponent(une[1]));
      return route.fulfill({
        json: {
          ...trouvee,
          journal: [
            { date: "2026-11-02", type: "envoi" },
            { date: "2026-11-09", type: "relance", note: "Mail au recruteur" },
          ],
        },
      });
    }
    return route.fulfill({ json: candidatures });
  });
  return creations;
}

const debordeEnLargeur = (page: Page) =>
  page.locator("[data-pipeline]").evaluate((el) => el.scrollWidth > el.clientWidth + 1);

test("ouvrir une carte affiche son journal et son action en attente", async ({ page }) => {
  await simulerApi(page);
  await page.goto("/candidatures");

  await page.getByRole("link", { name: /Brumeval/ }).click();

  const panneau = page.getByRole("complementary", { name: "Candidature Brumeval" });
  await expect(panneau.getByText("Mail au recruteur")).toBeVisible();
  await expect(panneau.getByRole("link", { name: "Relance" })).toHaveAttribute(
    "href",
    "/a-confirmer/7",
  );
  await page.getByRole("link", { name: "Fermer" }).click();
  await expect(panneau).toHaveCount(0);
});

test("les cartes sans action se replient, les Issues se comptent et se déplient", async ({
  page,
}) => {
  await simulerApi(page);
  await page.goto("/candidatures");

  await expect(page.getByRole("heading", { name: "Envoyée (1)" })).toBeVisible();
  // Brumeval a une Suggestion en attente : affichée. Cobaltix et Dunalis, sans action : repliées.
  await expect(page.getByRole("link", { name: /Brumeval/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /Cobaltix/ })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Dunalis/ })).toHaveCount(0);

  await page.getByRole("button", { name: "1 sans action" }).click();
  await expect(page.getByRole("link", { name: /Cobaltix/ })).toBeVisible();

  const issues = page.getByRole("region", { name: "Issues" });
  await issues.getByRole("button", { name: "Refusée (1)" }).click();
  await expect(issues.getByRole("link", { name: /Dunalis/ })).toBeVisible();
});

test("créer une Candidature à la main depuis une URL l'ajoute au pipeline", async ({ page }) => {
  const creations = await simulerApi(page);
  await page.goto("/candidatures");

  await page.getByRole("button", { name: "Nouvelle Candidature" }).click();
  await page.getByLabel("URL de l'Offre").fill("https://example.com/pixelia/1");
  await page.getByRole("button", { name: "Créer" }).click();

  // Sans action, la nouvelle carte est repliée avec Cobaltix : le compte la compte déjà.
  const colonne = page.getByRole("region", { name: "En préparation" });
  await expect(colonne.getByRole("heading", { name: "En préparation (2)" })).toBeVisible();
  await colonne.getByRole("button", { name: "2 sans action" }).click();
  await expect(colonne.getByText("Pixelia")).toBeVisible();
  expect(creations).toEqual([
    { url: "https://example.com/pixelia/1", entreprise: "", titre: "", ville: "" },
  ]);
});

test("les badges des actions en attente s'affichent sur les cartes", async ({ page }) => {
  await simulerApi(page);
  await page.goto("/candidatures");

  const brumeval = page.getByRole("link", { name: /Brumeval/ });
  await expect(
    brumeval.getByRole("note", { name: "Suggestion en attente : Relance" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "1 sans action" }).click();
  await expect(page.getByRole("link", { name: /Cobaltix/ }).getByRole("note")).toHaveCount(0);
});

test("sur téléphone, le pipeline défile à l'horizontale et le panneau prend l'écran", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await simulerApi(page);
  await page.goto("/candidatures?dossier=Brumeval_2026-11-01");

  const panneau = page.getByRole("complementary", { name: "Candidature Brumeval" });
  await expect(panneau).toBeVisible();
  // L'entrée animée de la page décale un instant le panneau : on attend qu'elle se pose.
  await expect
    .poll(async () => {
      const b = (await panneau.boundingBox())!;
      return [b.x, Math.round(b.y), b.width, Math.round(b.height)];
    })
    .toEqual([0, 0, 390, 800]);

  await page.getByRole("link", { name: "Fermer" }).click();
  expect(await debordeEnLargeur(page)).toBe(true);
});

test("sur PC, le pipeline tient sur l'écran et le panneau s'ouvre à droite", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await simulerApi(page);
  await page.goto("/candidatures");

  await expect(page.getByRole("region", { name: "Issues" })).toBeVisible();
  expect(await debordeEnLargeur(page)).toBe(false);

  await page.getByRole("link", { name: /Brumeval/ }).click();

  const panneau = page.getByRole("complementary", { name: "Candidature Brumeval" });
  await expect(panneau).toBeVisible();
  const boite = (await panneau.boundingBox())!;
  expect(boite.x + boite.width).toBeCloseTo(1440, 0);
  expect(boite.height).toBeGreaterThan(400);
  // Le pipeline reste visible à gauche du panneau, sans passer dessous.
  const pipeline = (await page.locator("[data-pipeline]").boundingBox())!;
  expect(pipeline.x + pipeline.width).toBeLessThanOrEqual(boite.x + 1);
  await expect(page.getByRole("region", { name: "En préparation" })).toBeInViewport();
});

test("à 768 px, le panneau ouvert fait défiler le pipeline sans écraser les colonnes", async ({
  page,
}) => {
  await page.setViewportSize({ width: 768, height: 900 });
  await simulerApi(page);
  await page.goto("/candidatures?dossier=Brumeval_2026-11-01");

  await expect(page.getByRole("complementary", { name: "Candidature Brumeval" })).toBeVisible();
  // Barre d'onglets, six colonnes et panneau ne tiennent pas ensemble : le pipeline défile…
  expect(await debordeEnLargeur(page)).toBe(true);
  // …mais la page elle-même ne déborde pas, et chaque colonne reste lisible.
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  for (const nom of ["En préparation", "Envoyée", "Issues"]) {
    const colonne = (await page.getByRole("region", { name: nom }).boundingBox())!;
    expect(colonne.width).toBeGreaterThanOrEqual(176);
  }
});
