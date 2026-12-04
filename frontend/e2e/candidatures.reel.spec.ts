import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : aucune route simulée, en lecture seule.
test("le pipeline réel range la Candidature envoyée, avec son badge et son journal", async ({
  page,
}) => {
  await page.goto("/candidatures");

  const carte = page
    .getByRole("region", { name: "Envoyée" })
    .getByRole("link", { name: /Brumeval/ });
  await expect(carte.getByTestId("badge-action")).toHaveText("Sans réponse");
  await carte.click();

  const panneau = page.getByRole("complementary", { name: "Candidature Brumeval" });
  await expect(panneau.getByRole("region", { name: "Journal" })).toBeVisible();
  await expect(panneau.getByRole("link", { name: "Sans réponse" })).toBeVisible();
});
