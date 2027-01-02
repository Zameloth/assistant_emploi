import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Candidature = components["schemas"]["CandidatureDuPipeline"];
type VueEnvoi = components["schemas"]["VueEnvoi"];
type Formulaire = components["schemas"]["Formulaire"];

const DOSSIER = "Pixelia_2026-12-03";
const URL_OFFRE = "https://boards.greenhouse.io/pixelia/jobs/4000001";

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  etat: "prete" as "prete" | "envoyee",
  sansDossierEnBase: false,
  refusNavigateur: null as string | null,
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = decodeURIComponent(new URL(requete.url).pathname);
    const corps = ["POST", "PUT"].includes(requete.method)
      ? await requete.json().catch(() => null)
      : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    if (chemin === "/api/candidatures") return Response.json([carte()]);
    if (chemin === `/api/candidatures/${DOSSIER}`)
      return Response.json({ ...carte(), journal: [] });
    if (chemin === `/api/candidatures/${DOSSIER}/formulaire`)
      return faux.sansDossierEnBase
        ? Response.json({ detail: DOSSIER }, { status: 404 })
        : Response.json(formulaire());
    if (chemin === `/api/candidatures/${DOSSIER}/envoi` && requete.method === "GET")
      return Response.json(envoi());
    if (chemin === `/api/candidatures/${DOSSIER}/envoi/navigateur` && requete.method === "POST")
      return faux.refusNavigateur
        ? Response.json({ detail: faux.refusNavigateur }, { status: 409 })
        : new Response(null, { status: 202 });
    if (chemin === `/api/candidatures/${DOSSIER}/pre-remplissage`)
      return Response.json(
        { etat: "demande", demande_le: "2026-12-05T09:00:00Z" },
        { status: 202 },
      );
    if (chemin === `/api/candidatures/${DOSSIER}/envoi` && requete.method === "POST") {
      faux.etat = "envoyee";
      return new Response(null, { status: 204 });
    }
    if (chemin.startsWith(`/api/candidatures/${DOSSIER}/envoi/pdf/`))
      return new Response(new Blob(["%PDF-1.5"], { type: "application/pdf" }));
    return Response.json({ detail: "inconnu" }, { status: 404 });
  };
  return { api: creerClient(fetchFaux) };
});

function carte(): Candidature {
  return {
    dossier: DOSSIER,
    etat: faux.etat,
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: URL_OFFRE,
    creee_le: "2026-12-01",
    envoyee_le: faux.etat === "envoyee" ? "2026-12-06" : null,
    source_envoi: faux.etat === "envoyee" ? "LinkedIn" : null,
    importee: false,
    suggestions_en_attente: [],
    a_relire: false,
    ouvert: true,
  };
}

function envoi(): VueEnvoi {
  const { champs_usuels, lettre_en_texte } = formulaire();
  return {
    dossier: DOSSIER,
    etat: faux.etat,
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: URL_OFFRE,
    offre_id: 4,
    source_suggeree: "LinkedIn",
    pdfs: [
      { document: "cv", nom: "CV Camille Martin.pdf" },
      { document: "lettre", nom: "Lettre de motivation Camille Martin.pdf" },
    ],
    champs_usuels,
    lettre_en_texte,
    questions_indisponibles: faux.sansDossierEnBase
      ? "Questions, Réponses et prétentions indisponibles : pas de Dossier de candidature."
      : null,
  };
}

function formulaire(): Formulaire {
  return {
    dossier: DOSSIER,
    etat: faux.etat,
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
      figees: null,
      retenues: 43000,
    },
    lettre_en_texte: "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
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
        reponse: "Vos modèles de vision m'intéressent.",
        caracteres: 36,
        erreur: null,
        rapport: null,
        signalements: [],
        erreur_passe: null,
        validee_le: "2026-12-02T10:00:00Z",
        premier_jet: "Vos modèles de vision m'intéressent.",
        retour: null,
        motifs_de_refus: [],
        validable: true,
      },
    ],
  };
}

beforeEach(() => {
  faux.etat = "prete";
  faux.sansDossierEnBase = false;
  faux.refusNavigateur = null;
  faux.appels = [];
  Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
});

describe("vue Envoi", () => {
  it("ouvre d'abord le lien de candidature de l'Offre", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);

    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });
    const lien = await within(vue).findByRole("link", { name: "Ouvrir l'Offre" });
    expect(lien).toHaveAttribute("href", URL_OFFRE);
    expect(lien).toHaveAttribute("target", "_blank");
  });

  it("« Ouvrir dans le navigateur supervisé » met l'ordre dans la file et le confirme", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    await userEvent.click(
      await within(vue).findByRole("button", { name: "Ouvrir dans le navigateur supervisé" }),
    );

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/envoi/navigateur`,
        corps: null,
      }),
    );
    expect(await within(vue).findByRole("status")).toHaveTextContent(
      "Ordre envoyé : l'Offre s'ouvre dans Neko.",
    );
  });

  it("« Pré-remplir » est juste après « Ouvrir dans le navigateur supervisé » (#95)", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });
    const ouvrir = await within(vue).findByRole("button", {
      name: "Ouvrir dans le navigateur supervisé",
    });

    const [preRemplir] = await within(vue).findAllByRole("button", { name: "Pré-remplir" });
    expect(within(vue).getAllByRole("button", { name: "Pré-remplir" })).toHaveLength(1);
    const suivants = within(vue)
      .getAllByRole("button")
      .filter((b) => ouvrir.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
    expect(suivants[0]).toBe(preRemplir);

    await userEvent.click(preRemplir);
    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/pre-remplissage`,
        corps: null,
      }),
    );
  });

  it("un refus de l'ordre est affiché", async () => {
    faux.refusNavigateur = "l'Offre de Pixelia n'a pas de lien à ouvrir";
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    await userEvent.click(
      await within(vue).findByRole("button", { name: "Ouvrir dans le navigateur supervisé" }),
    );

    expect(await within(vue).findByRole("alert")).toHaveTextContent("pas de lien à ouvrir");
  });

  it("les PDF passent par la feuille de partage du téléphone, sous les noms envoyés", async () => {
    const share = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { share, canShare: () => true });
    try {
      await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);

      const pdfs = await screen.findByRole("region", { name: "PDF" });
      const bouton = await within(pdfs).findByRole("button", {
        name: "Partager CV Camille Martin.pdf",
      });
      await waitFor(() => expect(bouton).toBeEnabled());
      await userEvent.click(bouton);

      expect(share).toHaveBeenCalledTimes(1);
      const [fichier] = share.mock.calls[0][0].files as File[];
      expect(fichier.name).toBe("CV Camille Martin.pdf");
      expect(fichier.type).toBe("application/pdf");
    } finally {
      Object.assign(navigator, { share: undefined, canShare: undefined });
    }
  });

  it("sans feuille de partage, chaque PDF se télécharge", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);

    const pdfs = await screen.findByRole("region", { name: "PDF" });
    const lien = await within(pdfs).findByRole("link", {
      name: "Télécharger Lettre de motivation Camille Martin.pdf",
    });
    expect(lien).toHaveAttribute("href", `/api/candidatures/${DOSSIER}/envoi/pdf/lettre`);
    expect(lien).toHaveAttribute("download", "Lettre de motivation Camille Martin.pdf");
  });

  it("les champs usuels, la lettre en texte et les Réponses se copient", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    const champs = await within(vue).findByRole("region", { name: "Champs usuels" });
    await userEvent.click(within(champs).getByRole("button", { name: "Copier Email" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("camille.martin@example.com");

    const lettre = within(vue).getByRole("region", { name: "Lettre en texte" });
    await userEvent.click(within(lettre).getByRole("button", { name: "Copier la lettre" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
    );

    const reponse = within(vue).getByRole("article", { name: "Pourquoi Pixelia ?" });
    await userEvent.click(within(reponse).getByRole("button", { name: "Copier la Réponse" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "Vos modèles de vision m'intéressent.",
    );
  });

  it("une Question ajoutée depuis la vue Envoi part en rédaction et vérification", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    const ajout = await within(vue).findByRole("form", { name: "Nouvelle Question" });
    await userEvent.type(within(ajout).getByLabelText("Question"), "Décrivez un projet.");
    await userEvent.click(within(ajout).getByRole("button", { name: "Ajouter" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/questions`,
        corps: { question: "Décrivez un projet.", limite: null },
      }),
    );
  });

  it("« Je l'ai envoyé » note l'Envoi avec la Source pré-remplie, puis revient à la Candidature", async () => {
    const { router } = await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    const envoye = await within(vue).findByRole("form", { name: "Je l'ai envoyé" });
    const source = within(envoye).getByRole("textbox", { name: "Source utilisée" });
    expect(source).toHaveValue("LinkedIn");
    await userEvent.clear(source);
    await userEvent.type(source, "Welcome to the Jungle");
    await userEvent.click(within(envoye).getByRole("button", { name: "Je l'ai envoyé" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/envoi`,
        corps: { source: "Welcome to the Jungle" },
      }),
    );
    await waitFor(() => expect(router.state.location.search).toEqual({ dossier: DOSSIER }));
  });

  it("une Candidature déjà envoyée ne se marque pas envoyée une seconde fois", async () => {
    faux.etat = "envoyee";
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    await within(vue).findByText("État : Envoyée");
    expect(within(vue).queryByRole("form", { name: "Je l'ai envoyé" })).toBeNull();
  });

  it("la carte d'une Candidature « prête » ouvre la vue Envoi", async () => {
    const { router } = await afficher("/candidatures", 390);

    await userEvent.click(await screen.findByRole("link", { name: /Pixelia/ }));

    await waitFor(() =>
      expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "envoi" }),
    );
    await screen.findByRole("complementary", { name: "Envoi Pixelia" });
  });

  it("l'action Envoi de l'onglet À confirmer ouvre la même vue", async () => {
    const { router } = await afficher("/a-confirmer", 390);

    const aEnvoyer = await screen.findByRole("region", { name: "À envoyer" });
    await userEvent.click(within(aEnvoyer).getByRole("link", { name: "Envoi Pixelia" }));

    await waitFor(() => expect(router.state.location.pathname).toBe("/candidatures"));
    expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "envoi" });
    await screen.findByRole("complementary", { name: "Envoi Pixelia" });
  });

  it("le panneau d'une Candidature « prête » propose de l'envoyer", async () => {
    const { router } = await afficher(`/candidatures?dossier=${DOSSIER}`, 390);

    await userEvent.click(await screen.findByRole("link", { name: "Envoyer le Dossier" }));

    await waitFor(() =>
      expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "envoi" }),
    );
  });

  it("sans Dossier en base, les champs et la lettre restent, et l'absence des Questions est expliquée", async () => {
    faux.sansDossierEnBase = true;
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=envoi`, 390);
    const vue = await screen.findByRole("complementary", { name: "Envoi Pixelia" });

    const champs = await within(vue).findByRole("region", { name: "Champs usuels" });
    await userEvent.click(within(champs).getByRole("button", { name: "Copier Email" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("camille.martin@example.com");
    expect(within(vue).getByRole("region", { name: "Lettre en texte" })).toBeInTheDocument();
    const questions = within(vue).getByRole("region", { name: "Questions de formulaire" });
    expect(questions).toHaveTextContent("pas de Dossier de candidature");
    expect(within(vue).queryByRole("form", { name: "Nouvelle Question" })).toBeNull();
    expect(within(vue).getByRole("form", { name: "Je l'ai envoyé" })).toBeInTheDocument();
  });
});
