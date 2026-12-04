import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : aucune route simulée, en lecture seule. On lit
// Cobaltix, que les e2e « À confirmer » ne modifient pas : ces specs ne dépendent pas de l'ordre.
test("le pipeline réel range la Candidature en préparation et ouvre son journal", async ({
  page,
}) => {
  await page.goto("/candidatures");

  await page
    .getByRole("region", { name: "En préparation" })
    .getByRole("link", { name: /Cobaltix/ })
    .click();

  const panneau = page.getByRole("complementary", { name: "Candidature Cobaltix" });
  await expect(panneau.getByRole("region", { name: "Journal" })).toContainText(
    "Annonce relue avec soin",
  );
});
