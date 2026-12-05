import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Candidature = components["schemas"]["CandidatureDuPipeline"];
type Formulaire = components["schemas"]["Formulaire"];
type Question = components["schemas"]["QuestionLue"];

const DOSSIER = "Pixelia_2026-12-03";

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  formulaire: null as null | Formulaire,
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
    const formulaire = faux.formulaire!;
    if (chemin === "/api/candidatures") return Response.json([carte()]);
    if (chemin === `/api/candidatures/${DOSSIER}`) return Response.json({ ...carte(), journal: [] });
    if (chemin === `/api/candidatures/${DOSSIER}/formulaire`) return Response.json(formulaire);
    if (chemin.endsWith("/questions") && requete.method === "POST") {
      const nouvelle = question(9, (corps as { question: string }).question, null, "a_generer");
      faux.formulaire = { ...formulaire, questions: [...formulaire.questions, nouvelle] };
      return Response.json(nouvelle, { status: 201 });
    }
    if (chemin.endsWith("/validation")) {
      const valide = { ...formulaire.questions[0], statut: "validee" as const };
      faux.formulaire = { ...formulaire, questions: [valide] };
      return Response.json(valide);
    }
    if (chemin.endsWith("/pretentions")) return new Response(null, { status: 204 });
    return Response.json({ detail: "inconnu" }, { status: 404 });
  };
  return { api: creerClient(fetchFaux) };
});

function carte(): Candidature {
  return {
    dossier: DOSSIER,
    etat: "prete",
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: null,
    creee_le: "2026-12-03",
    envoyee_le: null,
    suggestions_en_attente: [],
    a_relire: false,
  };
}

function question(
  id: number,
  texte: string,
  reponse: string | null,
  statut: Question["statut"],
  limite: number | null = null,
): Question {
  return {
    id,
    dossier: DOSSIER,
    nature: "question",
    question: texte,
    limite,
    origine: "saisie",
    obligatoire: false,
    ajoutee_le: "2026-12-05T09:00:00Z",
    statut,
    reponse,
    caracteres: reponse?.length ?? null,
    erreur: null,
    rapport: null,
    signalements: [],
    erreur_passe: null,
    validee_le: null,
  };
}

function formulaire(): Formulaire {
  return {
    dossier: DOSSIER,
    etat: "prete",
    ouvert: true,
    champs_usuels: {
      nom_complet: "Camille Martin",
      prenom: "Camille",
      nom: "Martin",
      email: "camille.martin@example.com",
      telephone: "Sur demande",
      linkedin: "https://www.linkedin.com/in/camille-martin-exemple",
      github: null,
      ville: "Paris",
      disponibilite: "Immédiate",
    },
    pretentions: {
      proposition: {
        montant: 43000,
        justification: "La cible (43 000 €) est dans la fourchette annoncée.",
        fourchette: { bas: 40000, haut: 48000 },
      },
      plancher: 38000,
      modifiees: null,
      retenues: 43000,
    },
    lettre_en_texte: "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
    questions: [
      question(1, "Pourquoi Pixelia ?", "Parce que vos modèles de vision m'intéressent.", "generee", 30),
    ],
  };
}

beforeEach(() => {
  faux.formulaire = formulaire();
  faux.appels = [];
  Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
});

describe("formulaire de candidature", () => {
  it("le panneau de la Candidature ouvre son formulaire", async () => {
    const { router } = await afficher(`/candidatures?dossier=${DOSSIER}`, 390);

    await userEvent.click(await screen.findByRole("link", { name: "Remplir le formulaire" }));

    await waitFor(() =>
      expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "formulaire" }),
    );
    await screen.findByRole("region", { name: "Champs usuels" });
  });

  it("chaque champ usuel, les prétentions et la lettre en texte se copient", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const champs = await screen.findByRole("region", { name: "Champs usuels" });
    await userEvent.click(within(champs).getByRole("button", { name: "Copier Email" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("camille.martin@example.com");

    const pretentions = screen.getByRole("region", { name: "Prétentions" });
    expect(within(pretentions).getByText(/dans la fourchette annoncée/)).toBeInTheDocument();
    await userEvent.click(within(pretentions).getByRole("button", { name: "Copier Prétentions" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("43000");

    const lettre = screen.getByRole("region", { name: "Lettre en texte" });
    await userEvent.click(within(lettre).getByRole("button", { name: "Copier la lettre" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
    );
  });

  it("Théo modifie les prétentions", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const pretentions = await screen.findByRole("region", { name: "Prétentions" });
    const montant = within(pretentions).getByRole("spinbutton", { name: "Prétentions retenues" });
    await userEvent.clear(montant);
    await userEvent.type(montant, "45500");
    await userEvent.click(within(pretentions).getByRole("button", { name: "Retenir" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "PUT",
        chemin: `/api/candidatures/${DOSSIER}/pretentions`,
        corps: { montant: 45500 },
      }),
    );
  });

  it("une Question collée avec sa limite part en génération", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const ajout = await screen.findByRole("form", { name: "Nouvelle Question" });
    await userEvent.type(within(ajout).getByLabelText("Question"), "Décrivez un projet.");
    await userEvent.type(within(ajout).getByLabelText("Limite de caractères"), "500");
    await userEvent.click(within(ajout).getByRole("button", { name: "Ajouter" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/questions`,
        corps: { question: "Décrivez un projet.", limite: 500 },
      }),
    );
    const nouvelle = await screen.findByRole("article", { name: "Décrivez un projet." });
    expect(within(nouvelle).getByText("En cours de rédaction")).toBeInTheDocument();
  });

  it("une Réponse retouchée au-delà de la limite ne se valide pas", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", { name: "Pourquoi Pixelia ?" });
    const texte = within(carteQuestion).getByRole("textbox", { name: "Réponse" });
    const valider = within(carteQuestion).getByRole("button", { name: "Valider" });
    expect(valider).toBeDisabled(); // 46 caractères pour une limite de 30
    expect(within(carteQuestion).getByText("46 / 30 caractères")).toBeInTheDocument();

    await userEvent.clear(texte);
    await userEvent.type(texte, "Vos modèles de vision.");
    expect(valider).toBeEnabled();
    await userEvent.click(valider);

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/questions/1/validation`,
        corps: { reponse: "Vos modèles de vision." },
      }),
    );
  });
});
