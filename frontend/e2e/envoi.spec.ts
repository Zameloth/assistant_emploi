import { expect, type Page, test } from "@playwright/test";
import type { components } from "../src/api/schema";

// `vite preview` ne sert pas l'API : on la simule au niveau du navigateur, avec les formes de
// réponse de l'API de la vue Envoi et du formulaire (les contrats sont testés côté Python).
type Candidature = components["schemas"]["CandidatureDuPipeline"];
type VueEnvoi = components["schemas"]["VueEnvoi"];
type Formulaire = components["schemas"]["Formulaire"];

const DOSSIER = "Pixelia_2026-12-03";
const LETTRE = "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin";
const REPONSE = "Vos modèles de vision m'intéressent.";

test.use({ viewport: { width: 390, height: 844 } });

async function simulerApi(page: Page) {
  let etat: Candidature["etat"] = "prete";
  const envois: unknown[] = [];
  const carte = (): Candidature => ({
    dossier: DOSSIER,
    etat,
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: "https://example.com/pixelia/1",
    creee_le: "2026-12-01",
    envoyee_le: etat === "envoyee" ? "2026-12-06" : null,
    source_envoi: etat === "envoyee" ? "LinkedIn" : null,
    importee: false,
    suggestions_en_attente: [],
    a_relire: false,
    ouvert: true,
  });
  const envoi = (): VueEnvoi => ({
    dossier: DOSSIER,
    etat,
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: "https://example.com/pixelia/1",
    offre_id: null,
    source_suggeree: "LinkedIn",
    pdfs: [
      { document: "cv", nom: "CV Camille Martin.pdf" },
      { document: "lettre", nom: "Lettre de motivation Camille Martin.pdf" },
    ],
    champs_usuels: formulaire().champs_usuels,
    lettre_en_texte: LETTRE,
    questions_indisponibles: null,
  });
  const formulaire = (): Formulaire => ({
    dossier: DOSSIER,
    etat,
    ouvert: true,
    champs_usuels: {
      nom_complet: "Camille Martin",
      prenom: "Camille",
      nom: "Martin",
      email: "camille.martin@example.com",
      telephone: "Sur demande",
      linkedin: null,
      github: null,
      ville: "Paris",
      disponibilite: "Immédiate",
      mobilite: "Paris, 45 min de trajet au plus",
    },
    pretentions: {
      proposition: { montant: 43000, justification: "La cible.", fourchette: null },
      plancher: 38000,
      figees: 43000,
      retenues: 43000,
    },
    lettre_en_texte: LETTRE,
    questions_a_choix: [],
    lecture_page: null,
    pre_remplissage: null,
    questions: [
      {
        id: 1,
        dossier: DOSSIER,
        nature: "question",
        question: "Pourquoi Pixelia ?",
        limite: 300,
        origine: "saisie",
        obligatoire: true,
        ajoutee_le: "2026-12-02T09:00:00Z",
        statut: "validee",
        reponse: REPONSE,
        caracteres: REPONSE.length,
        erreur: null,
        rapport: null,
        signalements: [],
        erreur_passe: null,
        validee_le: "2026-12-02T10:00:00Z",
        premier_jet: REPONSE,
        retour: null,
        motifs_de_refus: [],
        validable: true,
      },
    ],
  });
  await page.route("**/api/**", async (route) => {
    const requete = route.request();
    const chemin = decodeURIComponent(new URL(requete.url()).pathname);
    if (chemin === "/api/candidatures") return route.fulfill({ json: [carte()] });
    if (chemin === `/api/candidatures/${DOSSIER}`)
      return route.fulfill({ json: { ...carte(), journal: [] } });
    if (chemin === `/api/candidatures/${DOSSIER}/formulaire`)
      return route.fulfill({ json: formulaire() });
    if (chemin === `/api/candidatures/${DOSSIER}/envoi` && requete.method() === "POST") {
      envois.push(requete.postDataJSON());
      etat = "envoyee";
      return route.fulfill({ status: 204 });
    }
    if (chemin === `/api/candidatures/${DOSSIER}/envoi`) return route.fulfill({ json: envoi() });
    if (chemin.startsWith(`/api/candidatures/${DOSSIER}/envoi/pdf/`))
      return route.fulfill({ body: "%PDF-1.4", contentType: "application/pdf" });
    if (chemin === "/api/suggestions") return route.fulfill({ json: [] });
    return route.fulfill({ status: 404, json: { detail: "inconnu" } });
  });
  return envois;
}

test("sur téléphone, l'utilisateur copie les champs, la lettre et une Réponse, puis tape « Je l'ai envoyé »", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const envois = await simulerApi(page);
  await page.goto("/a-confirmer");

  await page
    .getByRole("region", { name: "À envoyer" })
    .getByRole("link", { name: "Envoi Pixelia" })
    .click();

  const vue = page.getByRole("complementary", { name: "Envoi Pixelia" });
  await expect(vue.getByRole("link", { name: "Ouvrir l'Offre" })).toHaveAttribute(
    "href",
    "https://example.com/pixelia/1",
  );
  await expect(vue.getByRole("region", { name: "PDF" })).toContainText("CV Camille Martin.pdf");

  await vue.getByRole("button", { name: "Copier Email" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
    "camille.martin@example.com",
  );
  await vue.getByRole("button", { name: "Copier la lettre" }).click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(LETTRE);
  await vue
    .getByRole("article", { name: "Pourquoi Pixelia ?" })
    .getByRole("button", { name: "Copier la Réponse" })
    .click();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(REPONSE);

  const envoye = vue.getByRole("form", { name: "Je l'ai envoyé" });
  await expect(envoye.getByRole("textbox", { name: "Source utilisée" })).toHaveValue("LinkedIn");
  await envoye.getByRole("button", { name: "Je l'ai envoyé" }).click();

  await expect(page.getByRole("complementary", { name: "Candidature Pixelia" })).toBeVisible();
  expect(envois).toEqual([{ source: "LinkedIn" }]);
});
