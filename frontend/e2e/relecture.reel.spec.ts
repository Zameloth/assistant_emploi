import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`) : le Dossier d'Orvanne est prêt à relire sur le
// persona, avec deux signalements de la Passe de vérification. Aucune route simulée.
const DOSSIER = "Orvanne_2026-11-20";
const CLONE = ".e2e-depot/depot/clone";

test.use({ viewport: { width: 1280, height: 900 } });

test("la relecture complète d'un Dossier jusqu'à « prête »", async ({ page }) => {
  await page.goto("/candidatures");

  const carte = page
    .getByRole("region", { name: "En préparation" })
    .getByRole("link", { name: /Orvanne/ });
  await expect(carte.getByRole("note", { name: "Dossier prêt à relire" })).toBeVisible();
  await carte.click();

  const relecture = page.getByRole("complementary", { name: `Relecture du Dossier ${DOSSIER}` });
  await expect(relecture.getByTitle("PDF du CV")).toBeVisible();
  await expect(relecture.getByRole("region", { name: "Accroche du CV" })).toContainText(
    "en production.",
  );
  const prete = relecture.getByRole("button", { name: "Marquer prête" });
  await expect(prete).toBeDisabled();
  await expect(relecture).toContainText("2 signalement(s) sans geste");

  const rapport = relecture.getByRole("region", { name: "Rapport de vérification" });
  await rapport
    .getByRole("group", { name: /livre en production/ })
    .getByRole("button", { name: "À corriger" })
    .click();
  await expect(relecture).toContainText("1 signalement(s) sans geste");
  await rapport
    .getByRole("group", { name: /Kubernetes/ })
    .getByRole("button", { name: "Faux signalement" })
    .click();

  await expect(prete).toBeEnabled();
  await prete.click();

  await expect(
    page.getByRole("region", { name: "Prête" }).getByRole("link", { name: /Orvanne/ }),
  ).toBeVisible();
  const candidature = `${CLONE}/Candidatures/${DOSSIER}`;
  expect(readFileSync(`${candidature}/suivi.yaml`, "utf8")).toMatch(/^etat: prete$/m);
  expect(existsSync(`${candidature}/CV Camille Martin.pdf`)).toBe(true);
  expect(existsSync(`${candidature}/Lettre de motivation Camille Martin.pdf`)).toBe(true);
  // « Le tout est commité » : sources, PDF compilés et copies ; rien ne reste hors de git.
  const nonSuivis = execFileSync("git", ["status", "--porcelain", "--untracked-files=all"], {
    cwd: CLONE,
    encoding: "utf8",
  });
  expect(nonSuivis).toBe("");
});
