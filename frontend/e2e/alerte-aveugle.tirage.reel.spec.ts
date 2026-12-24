import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : Zephyrine est une Offre `tirage`, déjà évaluée
// « passer » (score 41) puis tirée au sort par la commande ponctuelle (#103). Elle arrive au Tri
// sans rien de son Adéquation, jusqu'au premier geste de l'utilisateur (son Label du golden set).
// Ce fichier passe après `alerte-aveugle.reel.spec.ts` (Verdalia) et avant `labels.reel.spec.ts`,
// dont le rapport de stratification compte son go : il l'écarte ensuite, pour laisser la pile du
// Tri comme `tri.reel.spec.ts` l'attend.
test.use({ viewport: { width: 1280, height: 800 } });

const GOLDEN_SET = ".e2e-depot/depot/clone/evaluation/golden_set";
const TRAHISONS =
  /score|verdict|adequation|alerte_immediate|synthese|eliminations|criteres|passer|postuler/i;

test("une Offre tirage n'expose ni score ni Verdict avant le geste, puis les affiche", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const reponsesAvant: string[] = [];
  page.on("response", async (reponse) => {
    if (new URL(reponse.url()).pathname === "/api/tri") {
      const { pile } = await reponse.json();
      const zephyrine = pile.find((o: { entreprise: string }) => o.entreprise === "Zephyrine");
      reponsesAvant.push(JSON.stringify(zephyrine));
    }
  });

  await page.goto("/tri");
  await page
    .getByRole("list", { name: "Pile" })
    .getByRole("button", { name: /Zephyrine/ })
    .click();
  const carte = page.getByRole("article", { name: /Zephyrine/ });
  await expect(carte).toBeVisible();

  // Avant le geste : rien à l'écran...
  await expect(page.getByLabel("Score")).toHaveCount(0);
  await expect(page.getByText(/^(Postuler|Passer)$|Alerte immédiate|Python et SQL/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Je postule" })).toHaveCount(0);

  // ... ni dans les réponses de l'API (la pile, puis la fiche de l'Offre).
  const tri = await (await page.request.get("/api/tri")).json();
  const aveugle = tri.pile.find((o: { entreprise: string }) => o.entreprise === "Zephyrine");
  expect(aveugle.a_l_aveugle).toBe(true);
  expect(aveugle.adequation).toBeNull();
  const fiche = await page.request.get(`/api/offres/${aveugle.id}`);
  expect((await fiche.json()).adequation).toBeNull();
  const corps = [JSON.stringify(aveugle), await fiche.text(), ...reponsesAvant];
  expect(reponsesAvant.length).toBeGreaterThan(0);
  for (const texte of corps) {
    const sansCles = texte.replace(/"a_l_aveugle"|"adequation":null|"etat_adequation"/g, "");
    expect(sansCles).not.toMatch(TRAHISONS);
    expect(texte).not.toContain("41");
  }

  // Le geste : G (go), écrit comme Label du golden set sous `tirage_<id>`, puis le score s'affiche.
  await page.keyboard.press("g");
  const toast = page.getByRole("status");
  await expect(toast).toContainText("Go · Zephyrine");
  await expect(page.getByLabel("Score")).toHaveCount(0);
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect(carte.getByLabel("Score")).toHaveText("41");
  await expect(carte.getByText("Passer", { exact: true })).toBeVisible();
  expect(readFileSync(`${GOLDEN_SET}/tirage_${aveugle.id}.md`, "utf8")).toContain("valeur: go");
  const devoilee = await (await page.request.get(`/api/offres/${aveugle.id}`)).json();
  expect(devoilee.adequation.score).toBe(41);
  expect(devoilee.a_l_aveugle).toBe(false);

  // Le Tri continue normalement : « Pas intéressé » écarte l'Offre.
  await page.getByRole("button", { name: "Pas intéressé" }).click();
  await expect(toast).toContainText("Pas intéressé · Zephyrine");
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(async () => (await (await page.request.get(`/api/offres/${aveugle.id}`)).json()).decision)
    .toBe("ecartee");
});
