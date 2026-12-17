import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Candidature = components["schemas"]["CandidatureDuPipeline"];
type Relecture = components["schemas"]["Relecture"];

const DOSSIER = "Pixelia_2026-12-03";

// Un « backend » en mémoire : le fetch du client d'API y est branché. Il recalcule, comme l'API,
// les motifs qui refusent « prête » à partir des gestes.
const faux = vi.hoisted(() => ({
  relecture: null as null | Relecture,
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
    const relecture = faux.relecture!;
    if (chemin === "/api/candidatures") return Response.json([carte()]);
    if (chemin === `/api/candidatures/${DOSSIER}`) return Response.json({ ...carte(), journal: [] });
    if (chemin === `/api/candidatures/${DOSSIER}/relecture`) return Response.json(relecture);
    const geste = /\/signalements\/([^/]+)$/.exec(chemin);
    if (geste) {
      const signalements = relecture.signalements.map((s) =>
        s.id === geste[1] ? { ...s, geste: (corps as { geste: never }).geste } : s,
      );
      const sansGeste = signalements.filter((s) => !s.geste).length;
      faux.relecture = {
        ...relecture,
        signalements,
        motifs_de_refus: sansGeste ? [`${sansGeste} signalement(s) sans geste`] : [],
        prete_possible: sansGeste === 0,
      };
      return new Response(null, { status: 204 });
    }
    if (chemin.endsWith("/prete")) return new Response(null, { status: 204 });
    if (/\/(surcharges\/[^/]+|verification)$/.test(chemin)) return new Response(null, { status: 204 });
    return Response.json({ detail: "inconnu" }, { status: 404 });
  };
  return { api: creerClient(fetchFaux) };
});

function carte(): Candidature {
  return {
    dossier: DOSSIER,
    etat: "en_preparation",
    entreprise: "Pixelia",
    intitule: "Ingénieur ML",
    url: null,
    creee_le: "2026-12-03",
    envoyee_le: null,
    suggestions_en_attente: [],
    a_relire: true,
    ouvert: true,
  };
}

function signalement(id: string, affirmation: string): Relecture["signalements"][number] {
  return {
    id,
    affirmation,
    statut: "non_etayee",
    motif: "Aucune Fiche projet ne le dit.",
    fiche_id: null,
    passage: null,
    code: null,
    document: "lettre",
    macro: "motivation",
    texte_libre: null,
    geste: null,
  };
}

function relecture(): Relecture {
  return {
    dossier: DOSSIER,
    etat: "en_preparation",
    statut: "pret_a_relire",
    erreur: null,
    pdf: { cv: true, lettre: true },
    signalements: [
      signalement("a1", "j'ai déployé un modèle en production"),
      signalement("a2", "une expérience de Kubernetes"),
    ],
    affirmations_etayees: [],
    rapport: { checks: [{ id: "compilation", status: "ok", details: [] }], avertissements: [], reussi: true },
    passe_a_jour: true,
    erreur_passe: null,
    accroche: {
      base: "cv/cv_fr_ml.tex",
      segments: [
        { type: "egal", texte: "je les livre" },
        { type: "retrait", texte: "sous forme de services testés." },
        { type: "ajout", texte: "en production." },
      ],
    },
    modifications_de_contenu: [],
    surcharges: [],
    motifs_de_refus: ["2 signalement(s) sans geste"],
    prete_possible: false,
  };
}

beforeEach(() => {
  faux.relecture = relecture();
  faux.appels = [];
});

describe("écran de Relecture", () => {
  it("la carte « en préparation » porte un badge qui ouvre la Relecture", async () => {
    const { router } = await afficher("/candidatures", 1280);

    const carteDuDossier = await screen.findByRole("link", { name: /Pixelia/ });
    within(carteDuDossier).getByRole("note", { name: "Dossier prêt à relire" });
    await userEvent.click(carteDuDossier);

    await waitFor(() =>
      expect(router.state.location.search).toEqual({ dossier: DOSSIER, vue: "relecture" }),
    );
    await screen.findByRole("region", { name: "Rapport de vérification" });
  });

  it("« Marquer prête » attend un geste sur chaque signalement", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

    const rapport = await screen.findByRole("region", { name: "Rapport de vérification" });
    const prete = screen.getByRole("button", { name: "Marquer prête" });
    expect(prete).toBeDisabled();
    expect(screen.getByText("2 signalement(s) sans geste")).toBeInTheDocument();

    const premier = within(rapport).getByRole("group", { name: /déployé un modèle/ });
    await userEvent.click(within(premier).getByRole("button", { name: "À corriger" }));
    const second = within(rapport).getByRole("group", { name: /Kubernetes/ });
    await userEvent.click(within(second).getByRole("button", { name: "Faux signalement" }));

    await waitFor(() => expect(prete).toBeEnabled());
    expect(within(premier).getByRole("button", { name: "À corriger" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await userEvent.click(prete);

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/prete`,
        corps: null,
      }),
    );
    expect(faux.appels).toContainEqual({
      methode: "PUT",
      chemin: `/api/candidatures/${DOSSIER}/signalements/a2`,
      corps: { geste: "faux_signalement" },
    });
  });

  it("une négation honnête est un signalement localisé qui attend un geste, sous « Avertissements »", async () => {
    faux.relecture = {
      ...relecture(),
      signalements: [
        {
          ...signalement("n1", "Je n'ai jamais utilisé Spark"),
          statut: "negation",
          code: "terme_en_negation",
          motif: "« Spark » figure dans la liste « pas d'expérience », mais dans une négation.",
        },
      ],
      rapport: {
        checks: [{ id: "compilation", status: "ok", details: [] }],
        avertissements: [
          {
            code: "terme_en_negation",
            message: "« Spark » figure dans la liste « pas d'expérience », mais dans une négation.",
            document: "lettre",
            macro: "motivation",
            extrait: "Je n'ai jamais utilisé Spark",
          },
        ],
        reussi: true,
      },
      motifs_de_refus: ["1 signalement(s) sans geste"],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

    const rapport = await screen.findByRole("region", { name: "Rapport de vérification" });
    const negation = within(rapport).getByRole("group", { name: /jamais utilisé Spark/ });
    within(negation).getByText("Négation honnête");
    within(negation).getByText("lettre / motivation");
    within(rapport).getByRole("heading", { name: "Avertissements" });
    expect(within(rapport).getAllByText("lettre / motivation")).toHaveLength(2);
    expect(within(negation).queryByRole("button", { name: "À corriger" })).toBeNull();
    expect(within(negation).getByText("Négation honnête")).not.toHaveClass("text-destructive");
    await userEvent.click(within(negation).getByRole("button", { name: "J'assume cette négation" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Marquer prête" })).toBeEnabled());
    expect(faux.appels).toContainEqual({
      methode: "PUT",
      chemin: `/api/candidatures/${DOSSIER}/signalements/n1`,
      corps: { geste: "faux_signalement" },
    });
  });

  it("montre les PDF compilés et le diff de l'accroche", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

    const pdf = await screen.findByTitle("PDF du CV");
    expect(pdf).toHaveAttribute("src", `/api/candidatures/${DOSSIER}/pdf/cv`);
    await userEvent.click(screen.getByRole("tab", { name: "Lettre" }));
    expect(screen.getByTitle("PDF de la lettre")).toHaveAttribute(
      "src",
      `/api/candidatures/${DOSSIER}/pdf/lettre`,
    );
    const accroche = screen.getByRole("region", { name: "Accroche du CV" });
    expect(within(accroche).getByText("sous forme de services testés.").tagName).toBe("DEL");
    expect(within(accroche).getByText("en production.").tagName).toBe("INS");
  });

  it("sur téléphone, le même contenu s'empile ; sur PC, PDF et rapport côte à côte", async () => {
    const { unmount } = await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 390);
    const telephone = await screen.findByRole("complementary", { name: /Relecture du Dossier/ });
    await screen.findByRole("region", { name: "Rapport de vérification" });
    expect(telephone.querySelector("[data-disposition]")).toHaveAttribute(
      "data-disposition",
      "empilee",
    );
    unmount();

    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);
    const pc = await screen.findByRole("complementary", { name: /Relecture du Dossier/ });
    await screen.findByRole("region", { name: "Rapport de vérification" });
    expect(pc.querySelector("[data-disposition]")).toHaveAttribute("data-disposition", "cote");
  });

  it("une surcharge acceptée peut encore être refusée ; une surcharge refusée est définitive", async () => {
    faux.relecture = {
      ...relecture(),
      surcharges: [
        { macro: "conclusion", valeur: "Au plaisir.", justification: null, decision: "acceptee" },
        { macro: "valeur", valeur: null, justification: null, decision: "refusee" },
      ],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

    const acceptee = await screen.findByRole("group", { name: "Surcharge de \\conclusion" });
    const refusee = screen.getByRole("group", { name: "Surcharge de \\valeur" });
    within(acceptee).getByText("Acceptée");
    expect(within(acceptee).queryByRole("button", { name: "Accepter" })).toBeNull();
    expect(within(refusee).queryByRole("button")).toBeNull();

    await userEvent.click(within(acceptee).getByRole("button", { name: "Refuser" }));

    await waitFor(() =>
      expect(faux.appels).toContainEqual({
        methode: "POST",
        chemin: `/api/candidatures/${DOSSIER}/surcharges/conclusion`,
        corps: { decision: "refusee" },
      }),
    );
  });

  it("une modification de contenu déjà décidée reste non révisable, contrairement à une surcharge", async () => {
    faux.relecture = {
      ...relecture(),
      modifications_de_contenu: [
        {
          id: 1,
          fichier: "cv/cv_fr_ml.tex",
          justification: "Plus précis.",
          diff: "-a +b",
          avant: "a",
          apres: "b",
          proposee_le: "2026-12-04T09:00:00Z",
          statut: "acceptee",
        },
      ],
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

    const groupe = await screen.findByRole("group", { name: "Modification de cv/cv_fr_ml.tex" });

    within(groupe).getByText("Acceptée");
    expect(within(groupe).queryByRole("button")).toBeNull();
  });

  const RELANCER = { name: "Relancer la vérification" };

  it("pas de « Relancer la vérification » quand tout passe et que la passe est à jour", async () => {
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);
    await screen.findByRole("region", { name: "Rapport de vérification" });

    expect(screen.queryByRole("button", RELANCER)).toBeNull();
  });

  it.each(["echec", "non_evalue"] as const)(
    "« Relancer la vérification » est proposé quand une vérification est %s, passe à jour",
    async (status) => {
      faux.relecture = {
        ...relecture(),
        rapport: { checks: [{ id: "compilation", status, details: [] }], avertissements: [], reussi: false },
      };
      await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);

      await userEvent.click(await screen.findByRole("button", RELANCER));

      await waitFor(() =>
        expect(faux.appels.map((a) => a.chemin)).toContain(
          `/api/candidatures/${DOSSIER}/verification`,
        ),
      );
    },
  );

  it("« Relancer la vérification » n'est pas proposé une fois la Candidature abandonnée", async () => {
    faux.relecture = {
      ...relecture(),
      etat: "abandonnee",
      rapport: { checks: [{ id: "compilation", status: "echec", details: [] }], avertissements: [], reussi: false },
    };
    await afficher(`/candidatures?dossier=${DOSSIER}&vue=relecture`, 1280);
    await screen.findByRole("region", { name: "Rapport de vérification" });

    expect(screen.queryByRole("button", RELANCER)).toBeNull();
  });
});
