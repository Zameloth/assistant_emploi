import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : aucune route simulée.
test("confirmer « sans réponse » écrit la transition dans le Dépôt emploi", async ({ page }) => {
  const suivi = ".e2e-depot/depot/clone/Candidatures/Brumeval_2026-11-01/suivi.yaml";
  expect(readFileSync(suivi, "utf8")).toMatch(/^etat: envoyee$/m);
  await page.goto("/a-confirmer");

  await expect(page.getByRole("link", { name: /Brumeval/ })).toBeVisible();
  await page.getByRole("button", { name: "Confirmer" }).click();

  await expect(page.getByText("Rien à confirmer.")).toBeVisible();
  expect(readFileSync(suivi, "utf8")).toMatch(/^etat: sans_reponse$/m);
});
