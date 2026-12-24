import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : Verdalia est une Offre d'alerte tirée au sort,
// évaluée « passer » (score 38) ; elle arrive en tête de la pile de Tri, sans rien de son
// Adéquation, jusqu'au premier geste de l'utilisateur (son Label du golden set).
// Ce fichier passe avant `labels.reel.spec.ts` et `tri.reel.spec.ts` : il labellise Verdalia
// (go) puis l'écarte, pour laisser leurs piles comme elles les attendent.
test.use({ viewport: { width: 1280, height: 800 } });

const GOLDEN_SET = ".e2e-depot/depot/clone/evaluation/golden_set";
const TRAHISONS =
  /score|verdict|adequation|alerte_immediate|synthese|eliminations|criteres|passer|postuler/i;

test("une Offre d'alerte tirée n'expose ni score ni Verdict avant le geste, puis les affiche", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const reponsesAvant: string[] = [];
  page.on("response", async (reponse) => {
    const chemin = new URL(reponse.url()).pathname;
    if (chemin === "/api/tri") {
      // Ce que l'écran a reçu de la pile, pour l'Offre à l'aveugle seulement.
      const { pile } = await reponse.json();
      const verdalia = pile.find((o: { entreprise: string }) => o.entreprise === "Verdalia");
      reponsesAvant.push(JSON.stringify(verdalia));
    }
  });

  await page.goto("/tri");
  // Les Offres à l'aveugle sont rangées par hachage, pas par arrivée : on choisit la sienne dans
  // la pile, sans supposer qu'elle est la première.
  await page
    .getByRole("list", { name: "Pile" })
    .getByRole("button", { name: /Verdalia/ })
    .click();
  const carte = page.getByRole("article", { name: /Verdalia/ });
  await expect(carte).toBeVisible();

  // Avant le geste : rien à l'écran...
  await expect(page.getByLabel("Score")).toHaveCount(0);
  await expect(page.getByText(/^(Postuler|Passer)$|Alerte immédiate|Python et SQL/)).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Je postule" })).toHaveCount(0);

  // ... ni dans les réponses de l'API (la pile, puis la fiche de l'Offre).
  const tri = await (await page.request.get("/api/tri")).json();
  const aveugle = tri.pile.find((o: { entreprise: string }) => o.entreprise === "Verdalia");
  expect(aveugle.a_l_aveugle).toBe(true);
  expect(aveugle.adequation).toBeNull();
  expect(tri.nb_passer).toBe(0);
  const fiche = await page.request.get(`/api/offres/${aveugle.id}`);
  expect((await fiche.json()).adequation).toBeNull();
  const corps = [JSON.stringify(aveugle), await fiche.text(), ...reponsesAvant];
  expect(reponsesAvant.length).toBeGreaterThan(0);
  for (const texte of corps) {
    const sansCles = texte.replace(/"a_l_aveugle"|"adequation":null|"etat_adequation"/g, "");
    expect(sansCles).not.toMatch(TRAHISONS);
    expect(texte).not.toContain("38");
  }

  // Le geste : G (go), annulable 5 s puis écrit comme Label du golden set par le service Dépôt.
  await page.keyboard.press("g");
  const toast = page.getByRole("status");
  await expect(toast).toContainText("Go · Verdalia");
  await expect(page.getByLabel("Score")).toHaveCount(0);
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect(carte.getByLabel("Score")).toHaveText("38");
  await expect(carte.getByText("Passer", { exact: true })).toBeVisible();
  expect(readFileSync(`${GOLDEN_SET}/alerte_${aveugle.id}.md`, "utf8")).toContain("valeur: go");
  const apres = await (await page.request.get("/api/tri")).json();
  // Au prochain chargement, une Offre « passer » est seulement comptée, comme toute autre.
  expect(apres.pile.map((o: { id: number }) => o.id)).not.toContain(aveugle.id);
  expect(apres.nb_passer).toBe(1);
  const devoilee = await (await page.request.get(`/api/offres/${aveugle.id}`)).json();
  expect(devoilee.adequation.score).toBe(38);
  expect(devoilee.a_l_aveugle).toBe(false);

  // Le Tri continue normalement : « Pas intéressé » écarte l'Offre.
  await page.getByRole("button", { name: "Pas intéressé" }).click();
  await expect(toast).toContainText("Pas intéressé · Verdalia");
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(async () => (await (await page.request.get(`/api/offres/${aveugle.id}`)).json()).decision)
    .toBe("ecartee");
});
