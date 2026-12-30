import { readdirSync, readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : une série de deux Comparaisons, la nouvelle version
// en B pour Marelune, puis en A pour Vespera.
test.use({ viewport: { width: 1280, height: 800 } });

const PREFERENCES = ".e2e-depot/depot/clone/evaluation/redaction/preferences";
const VERSIONS = /v3|v4|modele-de-demo|ancienne|nouvelle/i;

test("une série se juge à l'aveugle, puis le rapport applique la règle des 50 %", async ({
  page,
}) => {
  const avantLeChoix: string[] = [];
  page.on("response", async (reponse) => {
    const { pathname } = new URL(reponse.url());
    if (pathname === "/api/labels/comparaisons") avantLeChoix.push(await reponse.text());
  });

  await page.goto("/labels");
  await page.getByRole("button", { name: "Comparaison" }).click();

  // Marelune : A et B côte à côte, sans version, ni à l'écran ni dans la réponse de l'API.
  await expect(page.getByText("Marelune · Ingénieur ML")).toBeVisible();
  const a = page.getByRole("region", { name: "A", exact: true });
  const b = page.getByRole("region", { name: "B", exact: true });
  await expect(a.getByText("Premier texte chez Marelune : 95 % de bonnes réponses.")).toBeVisible();
  await expect(b.getByText(/Second texte chez Marelune/)).toBeVisible();
  const [boiteA, boiteB] = [await a.boundingBox(), await b.boundingBox()];
  expect(boiteB!.x).toBeGreaterThan(boiteA!.x + boiteA!.width - 1);
  expect(boiteB!.y).toBeCloseTo(boiteA!.y, 0);
  await expect(page.getByText(VERSIONS)).toHaveCount(0);
  await expect.poll(() => avantLeChoix.length).toBeGreaterThan(0);
  for (const corps of avantLeChoix) expect(corps).not.toMatch(VERSIONS);

  // B, la nouvelle version : le choix dévoile les deux.
  await page.getByRole("button", { name: "Je préfère B" }).click();
  await expect(b.getByText(/Nouvelle version · v4 .* ton choix/)).toBeVisible();
  await expect(a.getByText(/Ancienne version · v3/)).toBeVisible();

  // Vespera, au clavier : B est cette fois l'ancienne.
  await page.getByRole("button", { name: "Continuer" }).click();
  await expect(page.getByText("Vespera · Ingénieur ML")).toBeVisible();
  await expect(page.getByText(VERSIONS)).toHaveCount(0);
  await page.keyboard.press("b");
  await expect(b.getByText(/Ancienne version · v3 .* ton choix/)).toBeVisible();

  // Une gagnée, une perdue : 50 % tout juste, la nouvelle remplace l'ancienne.
  const rapport = page.getByRole("article", { name: "Série essai-e2e" });
  await expect(rapport).toContainText("1 gagnée · 0 égalité · 1 perdue");
  await expect(rapport).toContainText("La nouvelle version remplace l'ancienne.");

  const fichiers = readdirSync(PREFERENCES).map((f) => readFileSync(`${PREFERENCES}/${f}`, "utf8"));
  expect(fichiers).toHaveLength(2);
  expect(fichiers.find((f) => f.includes("Marelune"))).toMatch(/choix: nouvelle\nnouvelle_en: b/);
  expect(fichiers.find((f) => f.includes("Vespera"))).toMatch(/choix: ancienne\nnouvelle_en: a/);
});
