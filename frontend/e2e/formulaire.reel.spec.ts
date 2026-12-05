import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`), sur téléphone : le formulaire de la Candidature
// d'Orvanne, dont une Réponse est générée. Aucune route simulée.
const DOSSIER = "Orvanne_2026-11-20";
const CLONE = ".e2e-depot/depot/clone";

test.use({ viewport: { width: 390, height: 844 } });

test("sur téléphone, Théo retouche et valide une Réponse, puis colle une Question", async ({
  page,
}) => {
  await page.goto(`/candidatures?dossier=${DOSSIER}`);
  await page.getByRole("link", { name: "Remplir le formulaire" }).click();

  const formulaire = page.getByRole("complementary", { name: "Formulaire de candidature" });
  await expect(formulaire.getByRole("region", { name: "Champs usuels" })).toContainText(
    "camille.martin@example.com",
  );
  await expect(formulaire.getByRole("region", { name: "Lettre en texte" })).toContainText(
    "J'ai construit un jeu de 60 questions pour évaluer un assistant.",
  );
  await expect(formulaire.getByRole("region", { name: "Prétentions" })).toContainText(
    "Aucune fourchette annoncée",
  );

  const question = formulaire.getByRole("article", {
    name: "Pourquoi souhaitez-vous rejoindre Orvanne ?",
  });
  await question.getByRole("textbox", { name: "Réponse" }).fill("Vos modèles servent des usines.");
  await question.getByRole("button", { name: "Valider" }).click();
  await expect(question).toContainText("Validée");

  const reponses = readFileSync(`${CLONE}/Candidatures/${DOSSIER}/reponses.md`, "utf8");
  expect(reponses).toContain("## Pourquoi souhaitez-vous rejoindre Orvanne ?");
  expect(reponses).toContain("Vos modèles servent des usines.");
  const log = execFileSync("git", ["log", "-1", "--format=%s", "--", `Candidatures/${DOSSIER}`], {
    cwd: CLONE,
    encoding: "utf8",
  });
  expect(log.trim()).toBe(`Candidature ${DOSSIER} : réponse`);

  const ajout = formulaire.getByRole("form", { name: "Nouvelle Question" });
  await ajout.getByLabel("Question").fill("Décrivez un projet dont vous êtes fière.");
  await ajout.getByLabel("Limite de caractères").fill("800");
  await ajout.getByRole("button", { name: "Ajouter" }).click();
  await expect(
    formulaire.getByRole("article", { name: "Décrivez un projet dont vous êtes fière." }),
  ).toContainText("En cours de rédaction");
});
