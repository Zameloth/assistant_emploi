import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

// Contre le vrai backend (`serveur-reel.py`), sur téléphone : la vue Envoi du Dossier « prête »
// de Velmora, dont les PDF sont copiés dans son dossier. Aucune route simulée. Chromium sous
// Linux n'a pas de feuille de partage : les PDF s'y téléchargent (la feuille de partage se
// vérifie à la main sur l'iPhone).
const DOSSIER = "Velmora_2026-11-25";
const CLONE = ".e2e-depot/depot/clone";

test.use({ viewport: { width: 390, height: 844 } });

test("sur téléphone, l'utilisateur ouvre la vue Envoi depuis la carte, copie, puis tape « Je l'ai envoyé »", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/candidatures");
  await page
    .getByRole("region", { name: "Prête" })
    .getByRole("link", { name: /Velmora/ })
    .click();

  const vue = page.getByRole("complementary", { name: "Envoi Velmora" });
  await expect(vue.getByRole("link", { name: "Ouvrir l'Offre" })).toHaveAttribute(
    "href",
    "https://example.com/velmora/1",
  );
  const cv = vue.getByRole("link", { name: "Télécharger CV Camille Martin.pdf" });
  const pdf = await page.request.get((await cv.getAttribute("href"))!);
  expect(pdf.headers()["content-type"]).toBe("application/pdf");
  expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");

  await vue.getByRole("button", { name: "Copier Email" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    "camille.martin@example.com",
  );

  const envoye = vue.getByRole("form", { name: "Je l'ai envoyé" });
  await envoye.getByRole("textbox", { name: "Source utilisée" }).fill("Welcome to the Jungle");
  await envoye.getByRole("button", { name: "Je l'ai envoyé" }).click();
  await expect(page.getByRole("complementary", { name: "Candidature Velmora" })).toBeVisible();

  const suivi = readFileSync(`${CLONE}/Candidatures/${DOSSIER}/suivi.yaml`, "utf8");
  expect(suivi).toContain("etat: envoyee");
  expect(suivi).toContain("variante_cv: cv_fr_velmora.tex");
  expect(suivi).toMatch(/envoi:\n {2}date: \d{4}-\d{2}-\d{2}\n {2}source: Welcome to the Jungle/);
  const log = execFileSync("git", ["log", "-1", "--format=%s", "--", `Candidatures/${DOSSIER}`], {
    cwd: CLONE,
    encoding: "utf8",
  });
  expect(log.trim()).toBe(`Candidature ${DOSSIER} : envoyée`);
});
