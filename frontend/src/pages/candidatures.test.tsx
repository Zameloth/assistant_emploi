import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Candidature = components["schemas"]["CandidatureDuPipeline"];
type Detail = components["schemas"]["CandidatureDetaillee"];

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  candidatures: [] as Candidature[],
  journaux: {} as Record<string, Detail["journal"]>,
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
  creation: null as null | { statut: number; corps: unknown },
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    const corps = requete.method === "POST" ? await requete.json().catch(() => null) : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    if (requete.method === "POST" && chemin === "/api/candidatures") {
      const { statut, corps: reponse } = faux.creation ?? { statut: 201, corps: {} };
      if (statut === 201) {
        faux.candidatures.push(candidature("Nouvelle_2026-12-03", "en_preparation", "Nouvelle"));
      }
      return Response.json(reponse, { status: statut });
    }
    const une = /^\/api\/candidatures\/([^/]+)$/.exec(chemin);
    if (une) {
      const trouvee = faux.candidatures.find((c) => c.dossier === decodeURIComponent(une[1]));
      return trouvee
        ? Response.json({ ...trouvee, journal: faux.journaux[trouvee.dossier] ?? [] })
        : Response.json({ detail: "inconnue" }, { status: 404 });
    }
    return Response.json(faux.candidatures);
  };
  return { api: creerClient(fetchFaux) };
});

function candidature(
  dossier: string,
  etat: Candidature["etat"],
  entreprise: string,
  reste: Partial<Candidature> = {},
): Candidature {
  return {
    dossier,
    etat,
    entreprise,
    intitule: "Data Analyst",
    url: null,
    creee_le: "2026-11-01",
    envoyee_le: null,
    source_envoi: null,
    importee: false,
    suggestions_en_attente: [],
    a_relire: false,
    ouvert: true,
    ...reste,
  };
}

beforeEach(() => {
  faux.candidatures = [];
  faux.journaux = {};
  faux.appels = [];
  faux.creation = null;
});

describe("onglet Candidatures", () => {
  it("range chaque Candidature dans la colonne de son état, les Issues dans une seule", async () => {
    // Une Suggestion en attente garde chaque carte affichée, hors des replis.
    const suggestions_en_attente = [{ id: 1, type: "relance" as const }];
    faux.candidatures = [
      candidature("A_1", "en_preparation", "Brumeval", { suggestions_en_attente }),
      candidature("B_1", "envoyee", "Cobaltix", { suggestions_en_attente }),
      candidature("C_1", "refusee", "Dunalis", { suggestions_en_attente }),
      candidature("D_1", "sans_reponse", "Embrun", { suggestions_en_attente }),
    ];
    await afficher("/candidatures");

    await screen.findByText("Brumeval");
    const colonne = (nom: string) => screen.getByRole("region", { name: nom });
    expect(within(colonne("En préparation")).getByText("Brumeval")).toBeInTheDocument();
    expect(within(colonne("Envoyée")).getByText("Cobaltix")).toBeInTheDocument();
    expect(within(colonne("Issues")).getByText("Dunalis")).toBeInTheDocument();
    expect(within(colonne("Issues")).getByText("Embrun")).toBeInTheDocument();
    expect(within(colonne("Prête")).queryByRole("listitem")).not.toBeInTheDocument();
  });

  it("chaque colonne affiche son compte dans son en-tête", async () => {
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval"),
      candidature("B_1", "envoyee", "Cobaltix"),
      candidature("C_1", "refusee", "Dunalis"),
    ];
    await afficher("/candidatures");

    await screen.findByRole("heading", { name: "Envoyée (2)" });
    const colonne = (nom: string) => screen.getByRole("region", { name: nom });
    expect(within(colonne("En préparation")).getByRole("heading")).toHaveTextContent(
      "En préparation (0)",
    );
    expect(within(colonne("Issues")).getByRole("heading")).toHaveTextContent("Issues (1)");
  });

  it("les cartes qui demandent une action restent affichées, les autres se replient et se déplient", async () => {
    faux.candidatures = [
      candidature("A_1", "en_preparation", "Brumeval", { a_relire: true }),
      candidature("B_1", "en_preparation", "Cobaltix"),
      candidature("C_1", "en_preparation", "Dunalis"),
      candidature("D_1", "prete", "Embrun"),
      candidature("E_1", "envoyee", "Fluvia", {
        suggestions_en_attente: [{ id: 1, type: "relance" }],
      }),
      candidature("F_1", "envoyee", "Gaudrix"),
      candidature("G_1", "en_entretien", "Hexalis"),
      candidature("H_1", "offre_recue", "Ivoria"),
    ];
    await afficher("/candidatures");

    await screen.findByText("Brumeval");
    const colonne = (nom: string) => screen.getByRole("region", { name: nom });
    for (const [nom, entreprise] of [
      ["En préparation", "Brumeval"],
      ["Prête", "Embrun"],
      ["Envoyée", "Fluvia"],
      ["En entretien", "Hexalis"],
      ["Offre reçue", "Ivoria"],
    ]) {
      expect(within(colonne(nom)).getByText(entreprise)).toBeInTheDocument();
    }
    expect(screen.queryByText("Cobaltix")).not.toBeInTheDocument();
    expect(screen.queryByText("Gaudrix")).not.toBeInTheDocument();
    // Le compte de l'en-tête reste celui de toute la colonne.
    expect(screen.getByRole("heading", { name: "En préparation (3)" })).toBeInTheDocument();

    const replie = within(colonne("En préparation")).getByRole("button", { name: "2 sans action" });
    expect(replie).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(replie);

    expect(replie).toHaveAttribute("aria-expanded", "true");
    expect(within(colonne("En préparation")).getByText("Cobaltix")).toBeInTheDocument();
    expect(within(colonne("En préparation")).getByText("Dunalis")).toBeInTheDocument();
    expect(screen.queryByText("Gaudrix")).not.toBeInTheDocument();
    await userEvent.click(replie);
    expect(screen.queryByText("Cobaltix")).not.toBeInTheDocument();
    expect(within(colonne("Prête")).queryByRole("button")).not.toBeInTheDocument();
  });

  it("la colonne Issues n'affiche que ses comptes par issue, chacun dépliable", async () => {
    faux.candidatures = [
      candidature("A_1", "refusee", "Brumeval"),
      candidature("B_1", "refusee", "Cobaltix"),
      candidature("C_1", "sans_reponse", "Dunalis"),
      candidature("D_1", "abandonnee", "Embrun"),
      candidature("E_1", "refusee", "Fluvia", {
        suggestions_en_attente: [{ id: 3, type: "reouverture" }],
      }),
    ];
    await afficher("/candidatures");

    const issues = await screen.findByRole("region", { name: "Issues" });
    expect(within(issues).getByRole("heading")).toHaveTextContent("Issues (5)");
    // Une Issue avec une Suggestion en attente (réouverture…) reste affichée.
    expect(within(issues).getByText("Fluvia")).toBeInTheDocument();
    for (const replie of ["Brumeval", "Cobaltix", "Dunalis", "Embrun"]) {
      expect(screen.queryByText(replie)).not.toBeInTheDocument();
    }
    // Les comptes par issue, du plus nombreux au moins nombreux.
    expect(
      within(issues)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Refusée (2)", "Abandonnée (1)", "Sans réponse (1)"]);

    const refusee = within(issues).getByRole("button", { name: "Refusée (2)" });
    expect(refusee).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(refusee);

    expect(refusee).toHaveAttribute("aria-expanded", "true");
    expect(within(issues).getByText("Brumeval")).toBeInTheDocument();
    expect(within(issues).getByText("Cobaltix")).toBeInTheDocument();
    expect(screen.queryByText("Dunalis")).not.toBeInTheDocument();
  });

  it("affiche en badge les Suggestions en attente sur la carte", async () => {
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval", {
        suggestions_en_attente: [
          { id: 1, type: "relance" },
          { id: 2, type: "sans_reponse" },
        ],
      }),
      candidature("B_1", "envoyee", "Cobaltix"),
    ];
    await afficher("/candidatures");

    const carte = (await screen.findByText("Brumeval")).closest("li") as HTMLElement;
    expect(
      within(carte).getByRole("note", { name: "Suggestion en attente : Relance" }),
    ).toBeInTheDocument();
    expect(
      within(carte).getByRole("note", {
        name: "Suggestion en attente : Passer à « sans réponse »",
      }),
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "1 sans action" }));
    const autre = screen.getByText("Cobaltix").closest("li") as HTMLElement;
    expect(within(autre).queryByRole("note")).not.toBeInTheDocument();
  });

  it("ouvrir une carte affiche son journal et ses actions en attente dans un panneau", async () => {
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval", {
        suggestions_en_attente: [{ id: 7, type: "relance" }],
      }),
      candidature("B_1", "prete", "Cobaltix"),
    ];
    faux.journaux.A_1 = [
      { date: "2026-11-02", type: "envoi" },
      { date: "2026-11-09", type: "relance", note: "Mail au recruteur" },
    ];
    const { router } = await afficher("/candidatures", 1280);

    await userEvent.click(await screen.findByRole("link", { name: /Brumeval/ }));

    const panneau = await screen.findByRole("complementary", { name: "Candidature Brumeval" });
    expect(router.state.location.search).toMatchObject({ dossier: "A_1" });
    const journal = await within(
      within(panneau).getByRole("region", { name: "Journal" }),
    ).findAllByRole("listitem");
    expect(journal.map((e) => e.textContent)).toEqual([
      expect.stringContaining("Envoi"),
      expect.stringMatching(/Relance.*Mail au recruteur/),
    ]);
    expect(within(panneau).getByRole("link", { name: /Relance/ })).toHaveAttribute(
      "href",
      "/a-confirmer/7",
    );
    // Le pipeline reste visible à côté du panneau.
    expect(screen.getByText("Cobaltix")).toBeInTheDocument();
  });

  it("la carte et la fiche montrent la Source de l'Envoi, et « importée » pour une Candidature passée", async () => {
    const suggestions_en_attente = [{ id: 1, type: "relance" as const }];
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval", {
        suggestions_en_attente,
        source_envoi: "inconnue",
        importee: true,
      }),
      candidature("B_1", "envoyee", "Cobaltix", {
        suggestions_en_attente,
        source_envoi: "LinkedIn",
      }),
      candidature("C_1", "prete", "Dunalis"),
    ];
    const { router } = await afficher("/candidatures", 1280);

    const carte = async (entreprise: string) =>
      (await screen.findByText(entreprise)).closest("li") as HTMLElement;
    expect(await carte("Brumeval")).toHaveTextContent("Source : inconnue · importée");
    expect(await carte("Cobaltix")).toHaveTextContent("Source : LinkedIn");
    expect(await carte("Cobaltix")).not.toHaveTextContent("importée");
    expect(await carte("Dunalis")).not.toHaveTextContent(/Source|importée/);

    const fiche = async (dossier: string, entreprise: string) => {
      await router.navigate({ to: "/candidatures", search: { dossier } });
      return screen.findByRole("complementary", { name: `Candidature ${entreprise}` });
    };
    expect(await fiche("A_1", "Brumeval")).toHaveTextContent("Source : inconnue · importée");
    const suivie = await fiche("B_1", "Cobaltix");
    expect(suivie).toHaveTextContent("Source : LinkedIn");
    expect(suivie).not.toHaveTextContent("importée");
    expect(await fiche("C_1", "Dunalis")).not.toHaveTextContent(/Source|importée/);
  });

  it("fermer le panneau revient au pipeline seul", async () => {
    faux.candidatures = [candidature("A_1", "envoyee", "Brumeval")];
    await afficher("/candidatures?dossier=A_1", 1280);

    await userEvent.click(await screen.findByRole("link", { name: "Fermer" }));

    await waitFor(() => expect(screen.queryByRole("complementary")).not.toBeInTheDocument());
  });

  it("Nouvelle Candidature envoie l'URL à l'API et ajoute la carte au pipeline", async () => {
    faux.creation = { statut: 201, corps: { dossier: "Nouvelle_2026-12-03", offre_id: 5 } };
    await afficher("/candidatures");

    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("URL de l'Offre"), "https://example.com/nouvelle/1");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    const colonne = screen.getByRole("region", { name: "En préparation" });
    // Sans action, la nouvelle carte est repliée : le compte de la colonne la compte déjà.
    await userEvent.click(await within(colonne).findByRole("button", { name: "1 sans action" }));
    expect(within(colonne).getByText("Nouvelle")).toBeInTheDocument();
    expect(within(colonne).getByRole("heading")).toHaveTextContent("En préparation (1)");
    expect(faux.appels).toContainEqual({
      methode: "POST",
      chemin: "/api/candidatures",
      corps: { url: "https://example.com/nouvelle/1", entreprise: "", titre: "", ville: "" },
    });
  });

  it("accepte un texte collé à la place d'une URL", async () => {
    faux.creation = { statut: 201, corps: { dossier: "Nouvelle_2026-12-03", offre_id: 5 } };
    await afficher("/candidatures");

    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("Texte de l'Offre"), "Brumeval recrute");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: "/api/candidatures",
        corps: { texte: "Brumeval recrute", entreprise: "", titre: "", ville: "" },
      }),
    );
  });

  it("sur un 422 à champs_manquants, affiche le message et ne propose que ces champs", async () => {
    faux.creation = {
      statut: 422,
      corps: {
        detail: {
          message: "Il manque l'entreprise et le titre de l'Offre.",
          champs_manquants: ["entreprise", "titre"],
        },
      },
    };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("Texte de l'Offre"), "Une annonce");
    expect(screen.queryByLabelText("Entreprise")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Il manque l'entreprise et le titre",
    );
    expect(screen.queryByLabelText("Ville")).not.toBeInTheDocument();
    faux.creation = { statut: 201, corps: { dossier: "Nouvelle_2026-12-03", offre_id: 5 } };
    await userEvent.type(screen.getByLabelText("Entreprise"), "Brumeval");
    await userEvent.type(screen.getByLabelText("Titre"), "Data Analyst");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    await waitFor(() =>
      expect(faux.appels.filter((a) => a.methode === "POST").at(-1)?.corps).toEqual({
        texte: "Une annonce",
        entreprise: "Brumeval",
        titre: "Data Analyst",
        ville: "",
      }),
    );
    await waitFor(() =>
      expect(screen.queryByLabelText("Texte de l'Offre")).not.toBeInTheDocument(),
    );
  });

  it("traite un 502 (page inaccessible) comme un 422 : message et champs à saisir", async () => {
    faux.creation = {
      statut: 502,
      corps: {
        detail: {
          message: "La page de l'Offre est inaccessible.",
          champs_manquants: ["entreprise", "titre", "ville"],
        },
      },
    };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("URL de l'Offre"), "https://example.com/x");

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "La page de l'Offre est inaccessible.",
    );
    expect(screen.getByLabelText("Entreprise")).toBeInTheDocument();
    expect(screen.getByLabelText("Titre")).toBeInTheDocument();
    expect(screen.getByLabelText("Ville")).toBeInTheDocument();
  });

  it("traite un 503 (modèle indisponible) comme un 422 : message et champs à saisir", async () => {
    faux.creation = {
      statut: 503,
      corps: {
        detail: {
          message: "Le modèle est indisponible.",
          champs_manquants: ["entreprise", "titre", "ville"],
        },
      },
    };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("URL de l'Offre"), "https://example.com/x");

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Le modèle est indisponible.");
    expect(screen.getByLabelText("Entreprise")).toBeInTheDocument();
    expect(screen.getByLabelText("Titre")).toBeInTheDocument();
    expect(screen.getByLabelText("Ville")).toBeInTheDocument();
  });

  it("garde un repli quand le detail d'un 422 est une chaîne", async () => {
    faux.creation = {
      statut: 422,
      corps: { detail: "entreprise et titre sont requis pour une Offre inconnue" },
    };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("Texte de l'Offre"), "Une annonce");

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("entreprise et titre sont requis");
    expect(screen.getByLabelText("Entreprise")).toBeInTheDocument();
    expect(screen.getByLabelText("Titre")).toBeInTheDocument();
  });

  it("sur une validation 422 en liste, demande une URL ou un texte sans ouvrir de champ", async () => {
    faux.creation = { statut: 422, corps: { detail: [{ msg: "Value error", loc: ["body"] }] } };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("URL ou le texte de l'Offre");
    expect(screen.queryByLabelText("Entreprise")).not.toBeInTheDocument();
  });

  it("un Entretien du journal affiche sa date, son heure et son type", async () => {
    faux.candidatures = [candidature("A_1", "en_entretien", "Brumeval")];
    faux.journaux.A_1 = [
      { date: "2026-12-10T14:30:00+01:00", type: "entretien", type_entretien: "technique" },
    ];
    await afficher("/candidatures?dossier=A_1", 1280);

    const journal = await screen.findByRole("region", { name: "Journal" });

    const entretien = await within(journal).findByRole("listitem");
    expect(entretien).toHaveTextContent("10 déc. 2026");
    expect(entretien).toHaveTextContent("14:30");
    expect(entretien).toHaveTextContent("Technique");
  });

  it("la carte d'une Issue dit laquelle", async () => {
    const suggestions_en_attente = [{ id: 1, type: "reouverture" as const }];
    faux.candidatures = [
      candidature("A_1", "refusee", "Brumeval", { suggestions_en_attente }),
      candidature("B_1", "sans_reponse", "Cobaltix", { suggestions_en_attente }),
      candidature("C_1", "envoyee", "Dunalis"),
    ];
    await afficher("/candidatures");

    const issues = await screen.findByRole("region", { name: "Issues" });

    expect(within(issues).getByText("Refusée")).toBeInTheDocument();
    expect(within(issues).getByText("Sans réponse")).toBeInTheDocument();
    const envoyee = screen.getByRole("region", { name: "Envoyée" });
    expect(within(envoyee).queryByText("Envoyée", { selector: "span" })).not.toBeInTheDocument();
  });
});
