import { expect, type Locator, type Page, test } from "@playwright/test";
import type { components } from "../src/api/schema";

// `vite preview` ne sert pas l'API : on simule `/api/tri` et `/api/labels` au niveau du navigateur
// (les contrats sont testés côté Python). Une pile longue, des textes longs : la pile et la carte
// débordent chacune de l'écran.
type OffreDuTri = components["schemas"]["OffreDuTri"];
type OffreSansAvis = components["schemas"]["OffreSansAvis"];

const TEXTE_LONG = Array.from(
  { length: 80 },
  (_, i) => `Ligne ${i + 1} : Python, SQL et des tableaux de bord pour l'équipe data.`,
).join("\n");

const entreprise = (i: number) => `Pixelia ${i + 1}`;

const offreDuTri = (i: number): OffreDuTri => ({
  id: i + 1,
  entreprise: entreprise(i),
  titre: "Ingénieur data",
  ville: "Paris",
  url: null,
  texte: TEXTE_LONG,
  a_l_aveugle: false,
  adequation: {
    score: 72,
    verdict: "postuler",
    condition: null,
    synthese: "Un poste qui colle.",
    alerte_immediate: false,
    criteres: [],
    eliminations: [],
  },
});

const offreSansAvis = (i: number): OffreSansAvis => ({
  id: i + 1,
  entreprise: entreprise(i),
  titre: "Ingénieur data",
  ville: "Paris",
  url: null,
  texte: TEXTE_LONG,
});

const OFFRES = 40;

async function simulerApi(page: Page) {
  await page.route("**/api/tri", (route) =>
    route.fulfill({
      json: {
        pile: Array.from({ length: OFFRES }, (_, i) => offreDuTri(i)),
        plus_tard: [],
        nb_passer: 3,
        nb_eliminees: 2,
      },
    }),
  );
  await page.route("**/api/labels", (route) =>
    route.fulfill({
      json: {
        pile: Array.from({ length: OFFRES }, (_, i) => offreSansAvis(i)),
        illisibles: [],
        stratification: {
          atteinte: false,
          avec_pieges: 1,
          cible_eliminees: 5,
          cible_go: 10,
          cible_no_go: 10,
          eliminees: 1,
          go: 2,
          no_go: 3,
          no_go_total: 3,
          pieges_manquants: [],
        },
      },
    }),
  );
}

const haut = async (el: Locator) => Math.round((await el.boundingBox())!.y);

/** Fait défiler la zone à la molette, comme le ferait Théo. */
async function defiler(page: Page, zone: Locator, dy: number) {
  const boite = (await zone.boundingBox())!;
  await page.mouse.move(boite.x + boite.width / 2, boite.y + boite.height / 2);
  await page.mouse.wheel(0, dy);
}

// Les deux pages à pile : leur chemin, leur titre et un geste sans motif (pour lever le toast).
const PAGES = [
  { nom: "Tri", chemin: "/tri", titre: "Tri", geste: "Je vois plus tard" },
  { nom: "Labels", chemin: "/labels", titre: "Labels", geste: "Go" },
] as const;

for (const { nom, chemin, titre } of PAGES) {
  test(`${nom}, sur PC : l'en-tête reste fixe, la pile et la carte défilent chacune dans leur zone`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 800 });
    await simulerApi(page);
    await page.goto(chemin);

    const entete = page.getByRole("heading", { level: 1, name: titre });
    const pile = page.locator("[data-defilement=pile]");
    const carte = page.locator("[data-defilement=carte]");
    await expect(page.getByRole("article", { name: /Pixelia 1 ·/ })).toBeVisible();
    // La page tient sur l'écran : ce sont les zones qui défilent, pas la page.
    // (L'entrée animée de la page la décale un instant : on attend qu'elle se pose.)
    await expect
      .poll(() => page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight))
      .toBe(true);
    for (const zone of [pile, carte]) {
      expect(await zone.evaluate((el) => el.scrollHeight > el.clientHeight + 100)).toBe(true);
    }

    const enteteAvant = await haut(entete);
    const carteAvant = await haut(carte);
    const pileAvant = await haut(pile.getByRole("listitem").first());

    // Faire défiler la pile ne déplace pas la carte.
    await defiler(page, pile, 600);
    await expect.poll(() => pile.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await carte.evaluate((el) => el.scrollTop)).toBe(0);
    expect(await haut(carte)).toBe(carteAvant);
    expect(await haut(entete)).toBe(enteteAvant);
    await expect(entete).toBeInViewport();

    // Faire défiler la carte ne déplace pas la pile.
    const pileDefilee = await haut(pile.getByRole("listitem").first());
    expect(pileDefilee).toBeLessThan(pileAvant);
    await defiler(page, carte, 600);
    await expect.poll(() => carte.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
    expect(await haut(pile.getByRole("listitem").first())).toBe(pileDefilee);
    expect(await haut(entete)).toBe(enteteAvant);
    await expect(entete).toBeInViewport();
    // Les boutons de gestes ou de Label suivent la carte : on les atteint au bas de sa zone.
    await carte.evaluate((el) => el.scrollTo({ top: el.scrollHeight }));
    await expect(carte.getByRole("button", { name: /^(Je postule|Go)$/ })).toBeInViewport();
  });
}

for (const { nom, chemin, geste } of PAGES) {
  test(`${nom}, sur PC : le toast « Annuler » ne recouvre pas les boutons de la carte suivante`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 800 });
    await simulerApi(page);
    await page.goto(chemin);
    const carte = page.locator("[data-defilement=carte]");

    await carte.getByRole("button", { name: geste, exact: true }).click();
    await expect(page.getByRole("status")).toBeVisible();
    await expect(page.getByRole("article", { name: /Pixelia 2 ·/ })).toBeVisible();
    await carte.evaluate((el) => el.scrollTo({ top: el.scrollHeight }));

    // Le toast ne chevauche aucun bouton de la carte.
    const toast = (await page.getByRole("status").boundingBox())!;
    for (const bouton of await carte.getByRole("button").all()) {
      await expect(bouton).toBeInViewport();
      const boite = (await bouton.boundingBox())!;
      const separes =
        toast.y + toast.height <= boite.y ||
        boite.y + boite.height <= toast.y ||
        toast.x + toast.width <= boite.x ||
        boite.x + boite.width <= toast.x;
      expect(separes).toBe(true);
    }
  });
}

for (const { nom, chemin } of PAGES) {
  test(`${nom}, sur téléphone : rien ne change, la page défile en entier`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 800 });
    await simulerApi(page);
    await page.goto(chemin);

    await expect(page.getByRole("article", { name: /Pixelia 1 ·/ })).toBeVisible();
    await expect(page.locator("[data-defilement=pile]")).toHaveCount(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollHeight > window.innerHeight),
    ).toBe(true);
    expect(
      await page
        .locator("[data-defilement=carte]")
        .evaluate((el) => getComputedStyle(el).overflowY),
    ).toBe("visible");
  });
}
