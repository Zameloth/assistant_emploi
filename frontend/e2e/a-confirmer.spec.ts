import { expect, type Page, test } from "@playwright/test";
import type { components } from "../src/api/schema";

// `vite preview` ne sert pas l'API : on la simule au niveau du navigateur, avec les formes de
// réponse de `/api/suggestions` (les contrats sont testés côté Python).
type Suggestion = components["schemas"]["SuggestionAffichee"];

async function simulerApi(page: Page, suggestions: Suggestion[]) {
  const appels: string[] = [];
  await page.route("**/api/messages/sans-suite", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/suggestions**", async (route) => {
    const requete = route.request();
    const chemin = new URL(requete.url()).pathname;
    const action = /^\/api\/suggestions\/(\d+)\/(confirmer|ecarter)$/.exec(chemin);
    if (action && requete.method() === "POST") {
      appels.push(`${action[2]} ${action[1]}`);
      suggestions = suggestions.filter((p) => p.id !== Number(action[1]));
      return route.fulfill({ status: 204 });
    }
    const une = /^\/api\/suggestions\/(\d+)$/.exec(chemin);
    if (une) {
      return route.fulfill({ json: suggestions.find((p) => p.id === Number(une[1])) });
    }
    return route.fulfill({ json: suggestions });
  });
  return appels;
}

const suggestion = (
  id: number,
  type: Suggestion["type"],
  entreprise: string,
): Suggestion => ({
  id,
  dossier: `${entreprise}_2026-11-01`,
  type,
  statut: "en_attente",
  creee_le: "2026-12-03T09:00:00+01:00",
  entreprise,
  intitule: "Data Analyst",
  date_entretien: null,
  type_entretien: null,
  message: null,
  saisie_entretien: type === "entretien" || type === "reouverture",
});

test("confirmer une suggestion la retire de l'onglet À confirmer", async ({ page }) => {
  const appels = await simulerApi(page, [suggestion(1, "sans_reponse", "Brumeval")]);
  await page.goto("/a-confirmer");

  await expect(page.getByRole("link", { name: /Brumeval/ })).toBeVisible();
  await page.getByRole("button", { name: "Confirmer" }).click();

  await expect(page.getByText("Rien à confirmer.")).toBeVisible();
  expect(appels).toEqual(["confirmer 1"]);
});

test("écarter une suggestion la retire de l'onglet sans la confirmer", async ({ page }) => {
  const appels = await simulerApi(page, [
    suggestion(1, "relance", "Brumeval"),
    suggestion(2, "abandon", "Cobaltix"),
  ]);
  await page.goto("/a-confirmer");

  await page
    .getByRole("listitem")
    .filter({ hasText: "Brumeval" })
    .getByRole("button", { name: "Écarter" })
    .click();

  await expect(page.getByRole("link", { name: /Brumeval/ })).toHaveCount(0);
  await expect(page.getByRole("link", { name: /Cobaltix/ })).toBeVisible();
  expect(appels).toEqual(["ecarter 1"]);
});

test("un Entretien se confirme depuis /a-confirmer/:id avec sa date et son type", async ({ page }) => {
  const appels = await simulerApi(page, [suggestion(3, "entretien", "Brumeval")]);
  await page.goto("/a-confirmer/3");

  await expect(page.getByRole("button", { name: "Confirmer" })).toBeDisabled();
  await page.getByLabel("Date et heure").fill("2026-12-10T14:30");
  await page.getByLabel("Type d'Entretien").selectOption("technique");
  await page.getByRole("button", { name: "Confirmer" }).click();

  await expect(page).toHaveURL(/\/a-confirmer$/);
  await expect(page.getByText("Rien à confirmer.")).toBeVisible();
  expect(appels).toEqual(["confirmer 3"]);
});

test("un refus détecté par email montre l'extrait du message avant confirmation", async ({
  page,
}) => {
  const refus: Suggestion = {
    ...suggestion(4, "refus", "Brumeval"),
    message: {
      objet: "Suite à votre candidature - Data Analyst",
      expediteur: "robin@brumeval.example.org",
      recu_le: "2026-12-08T09:00:00Z",
    },
  };
  const appels = await simulerApi(page, [refus]);
  await page.goto("/a-confirmer");

  const lien = page.getByRole("link", { name: /Brumeval/ });
  await expect(lien).toContainText("Refus reçu");
  await expect(lien).toContainText("Suite à votre candidature - Data Analyst");
  await expect(lien).toContainText("robin@brumeval.example.org");
  expect(appels).toEqual([]);
});
