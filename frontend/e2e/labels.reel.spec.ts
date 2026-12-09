import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : deux Offres à labelliser (les annonces des
// Candidatures du persona : Lumen Analytics et Atelier Quantique) et deux autres, labellisées il
// y a trois semaines, pour le mode cohérence. Chaque Label s'écrit après les 5 s du toast.
test.use({ viewport: { width: 1280, height: 800 } });

const GOLDEN_SET = ".e2e-depot/depot/clone/evaluation/golden_set";

test("l'onglet Labels n'affiche ni score ni Verdict, et écrit le Label dans le golden set", async ({
  page,
}) => {
  test.setTimeout(60_000);
  const reponses: string[] = [];
  page.on("response", async (reponse) => {
    if (new URL(reponse.url()).pathname.startsWith("/api/labels")) {
      reponses.push(await reponse.text());
    }
  });

  await page.goto("/labels");
  // La pile suit l'ordre des dossiers : Atelier Quantique d'abord.
  const carte = page.getByRole("article", { name: /Atelier Quantique/ });
  await expect(carte).toBeVisible();

  // Mode aveugle : aucune Adéquation, ni à l'écran ni dans les réponses de l'API.
  await expect(carte.getByText(/Ingénieur Machine Learning junior/).first()).toBeVisible();
  await expect(page.getByLabel("Score")).toHaveCount(0);
  await expect(page.getByText(/verdict|score|postuler|passer|alerte immédiate/i)).toHaveCount(0);
  expect(reponses.length).toBeGreaterThan(0);
  for (const corps of reponses) expect(corps).not.toMatch(/score|verdict|adequation|alerte/i);

  // Raccourci N, avec un motif ajouté depuis le toast.
  await page.keyboard.press("n");
  const toast = page.getByRole("status");
  await expect(toast).toContainText("No-go · Atelier Quantique");
  await toast.getByRole("button", { name: "Ajouter un motif" }).click();
  await page.getByText("Lieu", { exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "No-go" }).click();
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(() => readFileSync(`${GOLDEN_SET}/atelier_quantique_2026_11_03.md`, "utf8"), {
      timeout: 10_000,
    })
    .toMatch(/valeur: no-go\s+motif: lieu/);

  // Raccourci G : go, écrit après le toast.
  await expect(page.getByRole("article", { name: /Lumen Analytics/ })).toBeVisible();
  await page.keyboard.press("g");
  await expect(toast).toContainText("Go · Lumen Analytics");
  await expect(toast).toBeHidden({ timeout: 10_000 });
  await expect
    .poll(() => readFileSync(`${GOLDEN_SET}/lumen_analytics_2026_10_14.md`, "utf8"), {
      timeout: 10_000,
    })
    .toContain("valeur: go");

  await expect(page.getByText("Aucune Offre à labelliser.")).toBeVisible();
  // Ces go comptent ceux de Verdalia (Offre d'alerte) et de Zephyrine (Offre `tirage`), donnés
  // au Tri avant ce fichier.
  await expect(page.getByText("Go 10 / 15")).toBeVisible();
  await expect(page.getByText("No-go 6 / 15")).toBeVisible();
});

test("le mode cohérence re-présente les Offres sans leur Label et donne l'accord", async ({
  page,
}) => {
  const reponses: string[] = [];
  page.on("response", async (reponse) => {
    if (new URL(reponse.url()).pathname === "/api/labels/coherence") {
      reponses.push(await reponse.text());
    }
  });

  await page.goto("/labels");
  await page.getByRole("button", { name: "Cohérence" }).click();

  await expect(page.getByRole("article", { name: /Quasarion|Tramontane/ })).toBeVisible();
  await expect(page.getByText(/verdict|score|postuler|passer/i)).toHaveCount(0);
  expect(reponses.length).toBeGreaterThan(0);
  for (const corps of reponses) expect(corps).not.toMatch(/score|verdict|adequation|alerte/i);
  for (let i = 0; i < 2; i++) {
    // Les deux Offres, dans l'ordre que l'app choisit : la première en go, la seconde en no-go.
    await page.getByRole("button", { name: i === 0 ? "Go" : "No-go", exact: true }).click();
    await expect(page.getByText(new RegExp(`\\d sur ${i + 1} `))).toBeVisible();
  }

  await expect(page.getByText(/Accord avec toi-même : \d sur 2/)).toBeVisible();
  await expect(page.getByText(/Aucune Offre à re-labelliser/)).toBeVisible();
});
