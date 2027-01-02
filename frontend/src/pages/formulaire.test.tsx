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
  ouvert: true,
  neko: null as null | string,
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
    if (chemin === `/api/candidatures/${DOSSIER}`)
      return Response.json({ ...carte(), journal: [] });
    if (chemin === `/api/candidatures/${DOSSIER}/formulaire`) return Response.json(formulaire);
    if (chemin === "/api/navigateur") return Response.json({ url: faux.neko });
    if (chemin.endsWith("/questions/lecture")) {
      const lecture = {
        etat: "demandee" as const,
        demandee_le: "2026-12-05T09:00:00Z",
        cadres_ignores: [],
      };
      faux.formulaire = { ...formulaire, lecture_page: lecture };
      return Response.json(lecture, { status: 202 });
    }
    if (chemin.endsWith("/pre-remplissage")) {
      const pre = { etat: "demande" as const, demande_le: "2026-12-05T09:00:00Z", champs: [] };
      faux.formulaire = { ...formulaire, pre_remplissage: pre };
      return Response.json(pre, { status: 202 });
    }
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
    if (chemin.endsWith("/reponse") && requete.method === "PUT") {
      const texte = (corps as { reponse: string }).reponse;
      const retouchee = {
        ...formulaire.questions[0],
        statut: "a_verifier" as const,
        reponse: texte,
        validable: false,
        motifs_de_refus: ["la Réponse n'est pas encore rédigée et vérifiée"],
      };
      faux.formulaire = { ...formulaire, questions: [retouchee] };
      return Response.json(retouchee);
    }
    if (/\/signalements\/[^/]+$/.test(chemin)) return new Response(null, { status: 204 });
    if (chemin.endsWith("/generation")) return new Response(null, { status: 202 });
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
    source_envoi: null,
    importee: false,
    suggestions_en_attente: [],
    a_relire: false,
    ouvert: faux.ouvert,
  };
}

function question(
  id: number,
  texte: string,
  reponse: string | null,
  statut: Question["statut"],
  limite: number | null = null,
  reste: Partial<Question> = {},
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
    premier_jet: reponse,
    retour: null,
    motifs_de_refus:
      statut === "generee" ? [] : ["la Réponse n'est pas encore rédigée et vérifiée"],
    validable: statut === "generee",
    ...reste,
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
      mobilite: "Paris 20e, 60 min de trajet au plus",
    },
    pretentions: {
      proposition: {
        montant: 43000,
        justification: "La cible (43 000 €) est dans la fourchette annoncée.",
        fourchette: { bas: 40000, haut: 48000 },
      },
      plancher: 38000,
      figees: null,
      retenues: 43000,
    },
    lettre_en_texte: "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
    questions: [
      question(
        1,
        "Pourquoi Pixelia ?",
        "Parce que vos modèles de vision m'intéressent.",
        "generee",
        60,
        {
          obligatoire: true,
        },
      ),
    ],
    questions_a_choix: [],
    lecture_page: null,
    pre_remplissage: null,
  };
}

beforeEach(() => {
  faux.formulaire = formulaire();
  faux.appels = [];
  faux.ouvert = true;
  faux.neko = null;
  Object.assign(navigator, { clipboard: { writeText: vi.fn().mockResolvedValue(undefined) } });
});

const aChoix = (
  id: number,
  texte: string,
  proposition: Formulaire["questions_a_choix"][number]["proposition"],
  options: string[] | null = ["Oui", "Non"],
): Formulaire["questions_a_choix"][number] => ({
  id,
  question: texte,
  options,
  multiple: false,
  origine: "greenhouse",
  obligatoire: true,
  proposition,
  en_cours: false,
});

describe("formulaire de candidature", () => {
  it("un Choix proposé tiré du Profil s'affiche avec son doute dès que le modèle a répondu", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const texte = "Combien d'années en Python ?";
      const message = "Je cherche un choix dans ton Profil…";
      const options = ["Moins d'un an", "1 à 3 ans"];
      faux.formulaire = {
        ...formulaire(),
        questions: [],
        questions_a_choix: [
          { ...aChoix(1, texte, { choix: null, message }, options), en_cours: true },
        ],
      };
      await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);
      expect(await screen.findByRole("article", { name: texte })).toHaveTextContent(message);

      const choix = {
        option: "Moins d'un an",
        justification: "Un stage de 6 mois.",
        source: "profil" as const,
        doute: "j'hésite avec « 1 à 3 ans ».",
      };
      faux.formulaire = {
        ...faux.formulaire,
        questions_a_choix: [aChoix(1, texte, { choix, message: null }, options)],
      };
      await vi.advanceTimersByTimeAsync(5000);

      expect(await screen.findByText("À vérifier : j'hésite avec « 1 à 3 ans ».")).toBeVisible();
      expect(screen.getByRole("article", { name: texte })).toHaveTextContent("Source : Profil");
    } finally {
      vi.useRealTimers();
    }
  });

  it("une Question à choix montre son Choix proposé, sa source et son doute, et se copie", async () => {
    const message = "À toi de voir — ajoute « situation.relocation » aux Attentes.";
    faux.formulaire = {
      ...formulaire(),
      questions_a_choix: [
        aChoix(1, "Besoin d'un visa ?", {
          choix: {
            option: "Non",
            justification: "Pas besoin d'un visa en France.",
            source: "attentes",
            doute: "La question ne nomme pas le pays.",
          },
          message: null,
        }),
        aChoix(2, "Prêt à déménager ?", { choix: null, message }, null),
      ],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const visa = await screen.findByRole("article", { name: "Besoin d'un visa ?" });
    expect(visa).toHaveTextContent("Choix proposé : Non");
    expect(visa).toHaveTextContent("Pas besoin d'un visa en France.");
    expect(visa).toHaveTextContent("Source : Attentes");
    expect(visa).toHaveTextContent("À vérifier : La question ne nomme pas le pays.");
    await userEvent.click(within(visa).getByRole("button", { name: "Copier l'option" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("Non");

    const demenager = screen.getByRole("article", { name: "Prêt à déménager ?" });
    expect(demenager).toHaveTextContent(message);
    expect(demenager).toHaveTextContent("Options non lues");
    expect(within(demenager).queryByRole("button")).toBeNull();
  });

  it("le panneau de la Candidature ouvre son formulaire", async () => {
    const { router } = await afficher(`/candidatures?dossier=${DOSSIER}`, 390);

    await userEvent.click(await screen.findByRole("link", { name: "Remplir le formulaire" }));

    await waitFor(() =>
      expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "formulaire" }),
    );
    await screen.findByRole("region", { name: "Champs usuels" });
  });

  it("une Candidature à son Issue n'offre plus de remplir son formulaire", async () => {
    faux.ouvert = false;
    await afficher(`/candidatures?dossier=${DOSSIER}`, 390);

    await screen.findByRole("complementary", { name: /Pixelia/ });
    expect(screen.queryByRole("link", { name: "Remplir le formulaire" })).toBeNull();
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
    // la première copie fige les Prétentions proposées pour la Candidature
    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "PUT",
        chemin: `/api/candidatures/${DOSSIER}/pretentions`,
        corps: { montant: 43000 },
      }),
    );

    const lettre = screen.getByRole("region", { name: "Lettre en texte" });
    await userEvent.click(within(lettre).getByRole("button", { name: "Copier la lettre" }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "Madame, Monsieur,\n\nJe postule.\n\nCamille Martin",
    );
  });

  it("L'utilisateur modifie les prétentions", async () => {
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

  it("une Réponse retouchée repasse les vérifications avant de pouvoir être validée", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", { name: "Pourquoi Pixelia ?" });
    expect(within(carteQuestion).getByText("Obligatoire")).toBeInTheDocument();
    const texte = within(carteQuestion).getByRole("textbox", { name: "Réponse" });
    expect(within(carteQuestion).getByRole("button", { name: "Valider" })).toBeEnabled();

    await userEvent.clear(texte);
    await userEvent.type(texte, "  Vos modèles de vision.  ");
    expect(within(carteQuestion).getByText("22 / 60 caractères")).toBeInTheDocument();
    expect(within(carteQuestion).queryByRole("button", { name: "Valider" })).toBeNull();
    await userEvent.click(within(carteQuestion).getByRole("button", { name: "Revérifier" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "PUT",
        chemin: `/api/candidatures/${DOSSIER}/questions/1/reponse`,
        corps: { reponse: "  Vos modèles de vision.  " },
      }),
    );
    // la carte est relue avec son nouveau statut
    await waitFor(() =>
      expect(
        within(screen.getByRole("article", { name: "Pourquoi Pixelia ?" })).getByText(
          "En cours de vérification",
        ),
      ).toBeInTheDocument(),
    );
  });

  it("une Réponse au-delà de la limite ne se revérifie pas", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", { name: "Pourquoi Pixelia ?" });
    const texte = within(carteQuestion).getByRole("textbox", { name: "Réponse" });
    await userEvent.type(texte, " Et j'aime l'évaluation de modèles.");

    expect(within(carteQuestion).getByRole("button", { name: "Revérifier" })).toBeDisabled();
  });

  it("chaque signalement attend un geste, comme en Relecture, avant la validation", async () => {
    const inventee = {
      id: "a1",
      affirmation: "j'ai déployé un moteur de recommandation",
      statut: "non_etayee" as const,
      motif: "Aucune Fiche projet ne parle de recommandation.",
      fiche_id: null,
      passage: null,
      code: null,
      document: null,
      macro: null,
      texte_libre: "reponse_1",
      geste: null,
    };
    faux.formulaire = {
      ...formulaire(),
      questions: [
        question(1, "Pourquoi Pixelia ?", "Texte.", "generee", null, {
          signalements: [inventee],
          validable: false,
          motifs_de_refus: ["1 signalement(s) sans geste"],
        }),
      ],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", { name: "Pourquoi Pixelia ?" });
    expect(within(carteQuestion).getByRole("button", { name: "Valider" })).toBeDisabled();
    expect(within(carteQuestion).getByText("1 signalement(s) sans geste")).toBeInTheDocument();
    const signalement = within(carteQuestion).getByRole("group", {
      name: /moteur de recommandation/,
    });
    await userEvent.click(within(signalement).getByRole("button", { name: "À corriger" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "PUT",
        chemin: `/api/candidatures/${DOSSIER}/questions/1/signalements/a1`,
        corps: { geste: "a_corriger" },
      }),
    );
  });

  it("une négation honnête se confirme d'un bouton, avec la Question pour emplacement", async () => {
    const negation = {
      id: "n1",
      affirmation: "Je n'ai pas encore travaillé avec Kubernetes.",
      statut: "negation" as const,
      motif: "« Kubernetes » figure dans la liste « pas d'expérience », mais dans une négation.",
      fiche_id: null,
      passage: null,
      code: "terme_en_negation",
      document: "texte_libre" as const,
      macro: null,
      texte_libre: "reponse_1",
      geste: null,
    };
    faux.formulaire = {
      ...formulaire(),
      questions: [
        question(1, "Avez-vous de l'expérience avec Kubernetes ?", "Texte.", "generee", null, {
          signalements: [negation],
          validable: false,
          motifs_de_refus: ["1 signalement(s) sans geste"],
        }),
      ],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", {
      name: "Avez-vous de l'expérience avec Kubernetes ?",
    });
    const signalement = within(carteQuestion).getByRole("group", { name: /pas encore travaillé/ });
    expect(within(signalement).queryByRole("button", { name: "À corriger" })).toBeNull();
    expect(
      within(signalement).getByText(/Réponse : Avez-vous de l'expérience/),
    ).toBeInTheDocument();
    expect(within(signalement).queryByText("texte_libre / reponse_1")).toBeNull();
    await userEvent.click(
      within(signalement).getByRole("button", { name: "J'assume cette négation" }),
    );

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "PUT",
        chemin: `/api/candidatures/${DOSSIER}/questions/1/signalements/n1`,
        corps: { geste: "faux_signalement" },
      }),
    );
  });

  it("une Réponse en cours de rédaction peut être relancée", async () => {
    faux.formulaire = {
      ...formulaire(),
      questions: [question(1, "Pourquoi Pixelia ?", null, "a_generer")],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const carteQuestion = await screen.findByRole("article", { name: "Pourquoi Pixelia ?" });
    await userEvent.click(within(carteQuestion).getByRole("button", { name: "Régénérer" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/questions/1/generation`,
        corps: { retour: null },
      }),
    );
  });
});

describe("« Lire cette page » (#65)", () => {
  const lecture = (reste: Partial<NonNullable<Formulaire["lecture_page"]>>) => ({
    etat: "lue" as const,
    demandee_le: "2026-12-05T09:00:00Z",
    terminee_le: "2026-12-05T09:00:05Z",
    url: "https://candidature.example.com/postuler",
    questions_trouvees: 2,
    questions_ajoutees: 2,
    message: null,
    cadres_ignores: [],
    ...reste,
  });

  it("le bouton demande la lecture de la page du navigateur supervisé", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    await userEvent.click(await screen.findByRole("button", { name: "Lire cette page" }));
    expect(screen.queryByRole("button", { name: "Enregistrer cette page" })).toBeNull();

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/questions/lecture`,
        corps: null,
      }),
    );
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Lecture de la page du navigateur supervisé…",
    );
  });

  it("une lecture réussie dit combien de Questions elle a ajoutées", async () => {
    faux.formulaire = { ...formulaire(), lecture_page: lecture({}) };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await screen.findByRole("status")).toHaveTextContent(
      "2 Questions ajoutées depuis candidature.example.com",
    );
  });

  it("une page déjà lue, ou sans Question, le dit", async () => {
    faux.formulaire = {
      ...formulaire(),
      lecture_page: lecture({
        questions_trouvees: 0,
        questions_ajoutees: 0,
        message: "Aucune Question de formulaire sur cette page.",
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Aucune Question de formulaire sur cette page.",
    );
  });

  it("une lecture de l'onglet actif, faute de l'onglet de la Candidature, le dit (#118)", async () => {
    faux.formulaire = {
      ...formulaire(),
      lecture_page: lecture({
        repli: "Onglet actif lu : l'onglet de cette Candidature est fermé.",
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await screen.findByRole("status")).toHaveTextContent(
      "Onglet actif lu : l'onglet de cette Candidature est fermé. 2 Questions ajoutées",
    );
  });

  it("une lecture impossible s'affiche en erreur", async () => {
    faux.formulaire = {
      ...formulaire(),
      lecture_page: lecture({
        etat: "echec",
        url: null,
        questions_trouvees: null,
        questions_ajoutees: null,
        message: "Le navigateur supervisé ne répond pas : réessayez dans un instant.",
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Le navigateur supervisé ne répond pas",
    );
  });

  it("sur PC, Neko s'ouvre dans un écran partagé à côté du Dossier", async () => {
    faux.neko = "https://aspire.example.ts.net:8445";
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 1280);

    const neko = await screen.findByTitle("Navigateur supervisé");
    expect(neko).toHaveAttribute("src", "https://aspire.example.ts.net:8445");
    const dossier = screen.getByRole("complementary", { name: "Formulaire de candidature" });
    expect(within(dossier).getByRole("button", { name: "Lire cette page" })).toBeVisible();
  });

  it("sur téléphone, ou sans Neko configuré, pas d'écran partagé", async () => {
    faux.neko = "https://aspire.example.ts.net:8445";
    const { unmount } = await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);
    await screen.findByRole("button", { name: "Lire cette page" });
    expect(screen.queryByTitle("Navigateur supervisé")).toBeNull();
    unmount();

    faux.neko = null;
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 1280);
    await screen.findByRole("button", { name: "Lire cette page" });
    expect(screen.queryByTitle("Navigateur supervisé")).toBeNull();
  });
});

describe("« Pré-remplir » (#95)", () => {
  const preRemplissage = (
    reste: Partial<NonNullable<Formulaire["pre_remplissage"]>>,
  ): NonNullable<Formulaire["pre_remplissage"]> => ({
    etat: "fait",
    demande_le: "2026-12-05T09:00:00Z",
    termine_le: "2026-12-05T09:00:08Z",
    url: "https://job-boards.greenhouse.io/pixelia/jobs/4000001",
    ats: "greenhouse",
    champs: [],
    message: null,
    repli: null,
    ...reste,
  });
  const zone = () => screen.findByRole("group", { name: "Pré-remplissage" });

  it("le bouton, à côté de « Lire cette page », demande le pré-remplissage", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    await userEvent.click(await screen.findByRole("button", { name: "Pré-remplir" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/pre-remplissage`,
        corps: null,
      }),
    );
    expect(await within(await zone()).findByRole("status")).toHaveTextContent(
      "Pré-remplissage de la page du navigateur supervisé…",
    );
  });

  it("un pré-remplissage fait montre l'état de chaque champ, à relire avant de soumettre", async () => {
    faux.formulaire = {
      ...formulaire(),
      pre_remplissage: preRemplissage({
        champs: [
          { index: 0, libelle: "First Name", etat: "rempli" },
          { index: 1, libelle: "Last Name", etat: "deja_saisi" },
          { index: 5, libelle: "Pourquoi Pixelia ?", etat: "a_verifier" },
          { index: 6, libelle: "Country", etat: "obligatoire_non_rempli" },
        ],
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    const z = await zone();
    expect(await within(z).findByRole("status")).toHaveTextContent(
      "Pré-rempli sur job-boards.greenhouse.io : 1 rempli, 1 à vérifier, 1 obligatoire à remplir. Relisez, puis soumettez vous-même.",
    );
    const lignes = within(within(z).getByRole("list", { name: "État des champs" })).getAllByRole(
      "listitem",
    );
    expect(lignes.map((l) => l.textContent)).toEqual([
      "First Name : rempli",
      "Last Name : déjà saisi, laissé tel quel",
      "Pourquoi Pixelia ? : à vérifier",
      "Country : obligatoire, à remplir",
    ]);
  });

  it("un refus le dit, avec son message", async () => {
    faux.formulaire = {
      ...formulaire(),
      pre_remplissage: preRemplissage({
        etat: "echec",
        message:
          "Pas de pré-remplissage sur LinkedIn (ses conditions d'utilisation l'interdisent) : remplissez le formulaire vous-même depuis la vue Envoi.",
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await within(await zone()).findByRole("alert")).toHaveTextContent(
      "Pas de pré-remplissage sur LinkedIn",
    );
  });

  it("le remplissage de l'onglet actif, faute de l'onglet de la Candidature, le dit", async () => {
    faux.formulaire = {
      ...formulaire(),
      pre_remplissage: preRemplissage({
        repli: "Onglet actif rempli : l'onglet de cette Candidature est fermé.",
      }),
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=formulaire`, 390);

    expect(await within(await zone()).findByRole("status")).toHaveTextContent(
      /^Onglet actif rempli : l'onglet de cette Candidature est fermé\. Pré-rempli/,
    );
  });
});
