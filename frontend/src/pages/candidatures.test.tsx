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
    actions_en_attente: [],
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
    faux.candidatures = [
      candidature("A_1", "en_preparation", "Brumeval"),
      candidature("B_1", "envoyee", "Cobaltix"),
      candidature("C_1", "refusee", "Dunalis"),
      candidature("D_1", "sans_reponse", "Embrun"),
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

  it("affiche en badge les actions en attente sur la carte", async () => {
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval", {
        actions_en_attente: [
          { id: 1, type: "relance" },
          { id: 2, type: "sans_reponse" },
        ],
      }),
      candidature("B_1", "envoyee", "Cobaltix"),
    ];
    await afficher("/candidatures");

    const carte = (await screen.findByText("Brumeval")).closest("li") as HTMLElement;
    expect(within(carte).getByText("Relance")).toBeInTheDocument();
    expect(within(carte).getByText("Sans réponse")).toBeInTheDocument();
    const autre = screen.getByText("Cobaltix").closest("li") as HTMLElement;
    expect(within(autre).queryByTestId("badge-action")).not.toBeInTheDocument();
  });

  it("ouvrir une carte affiche son journal et ses actions en attente dans un panneau", async () => {
    faux.candidatures = [
      candidature("A_1", "envoyee", "Brumeval", {
        actions_en_attente: [{ id: 7, type: "relance" }],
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
    const journal = await within(within(panneau).getByRole("region", { name: "Journal" })).findAllByRole("listitem");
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
    await userEvent.type(screen.getByLabelText("URL de l'annonce"), "https://example.com/nouvelle/1");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    const colonne = screen.getByRole("region", { name: "En préparation" });
    expect(await within(colonne).findByText("Nouvelle")).toBeInTheDocument();
    expect(faux.appels).toContainEqual({
      methode: "POST",
      chemin: "/api/candidatures",
      corps: { url: "https://example.com/nouvelle/1" },
    });
  });

  it("accepte un texte collé à la place d'une URL", async () => {
    faux.creation = { statut: 201, corps: { dossier: "Nouvelle_2026-12-03", offre_id: 5 } };
    await afficher("/candidatures");

    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("Texte de l'annonce"), "Brumeval recrute");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: "/api/candidatures",
        corps: { texte: "Brumeval recrute" },
      }),
    );
  });

  it("sur un 422, affiche les champs manquants et permet de les saisir", async () => {
    faux.creation = {
      statut: 422,
      corps: { detail: "entreprise et titre sont requis pour une Offre inconnue" },
    };
    await afficher("/candidatures");
    await userEvent.click(await screen.findByRole("button", { name: "Nouvelle Candidature" }));
    await userEvent.type(screen.getByLabelText("Texte de l'annonce"), "Une annonce");
    expect(screen.queryByLabelText("Entreprise")).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("entreprise et titre sont requis");
    faux.creation = { statut: 201, corps: { dossier: "Nouvelle_2026-12-03", offre_id: 5 } };
    await userEvent.type(screen.getByLabelText("Entreprise"), "Brumeval");
    await userEvent.type(screen.getByLabelText("Titre"), "Data Analyst");
    await userEvent.click(screen.getByRole("button", { name: "Créer" }));

    await waitFor(() =>
      expect(faux.appels.filter((a) => a.methode === "POST").at(-1)?.corps).toEqual({
        texte: "Une annonce",
        entreprise: "Brumeval",
        titre: "Data Analyst",
      }),
    );
    await waitFor(() => expect(screen.queryByLabelText("Texte de l'annonce")).not.toBeInTheDocument());
  });
});
