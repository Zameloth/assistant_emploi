import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : aucune route simulée, en lecture seule. On lit
// Cobaltix, que les e2e « À confirmer » ne modifient pas : ces specs ne dépendent pas de l'ordre.
test("le pipeline réel range la Candidature en préparation et ouvre son journal", async ({
  page,
}) => {
  await page.goto("/candidatures");

  // Sans action, Cobaltix est replié dans « N sans action » : on déplie la colonne.
  const colonne = page.getByRole("region", { name: "En préparation" });
  await colonne.getByRole("button", { name: /sans action/ }).click();
  await colonne.getByRole("link", { name: /Cobaltix/ }).click();

  const panneau = page.getByRole("complementary", { name: "Candidature Cobaltix" });
  await expect(panneau.getByRole("region", { name: "Journal" })).toContainText(
    "Annonce relue avec soin",
  );
});
