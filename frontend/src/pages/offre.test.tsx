import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher, expectSansCouleur } from "@/test-utils";

type Fiche = components["schemas"]["FicheAffichee"];

const faux = vi.hoisted(() => ({
  fiche: null as Fiche | null,
  appels: [] as string[],
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    if (requete.method === "POST") {
      faux.appels.push(chemin);
      if (faux.fiche && chemin === "/api/candidatures") {
        faux.fiche = {
          ...faux.fiche,
          decision: "postulee",
          label: { valeur: "go", motif: null, note: null },
          dossier: "Pixelia_2026-12-03",
        };
        return Response.json({ dossier: "Pixelia_2026-12-03", offre_id: 4 }, { status: 201 });
      }
      if (faux.fiche && chemin === `/api/offres/${faux.fiche.id}/retirer-des-entreprises-cibles`) {
        faux.fiche = { ...faux.fiche, entreprise_cible: null };
      }
      return new Response(null, { status: 204 });
    }
    return faux.fiche && chemin === `/api/offres/${faux.fiche.id}`
      ? Response.json(faux.fiche)
      : Response.json({ detail: "Offre inconnue" }, { status: 404 });
  };
  return { api: creerClient(fetchFaux) };
});

function fiche(reste: Partial<Fiche> = {}): Fiche {
  return {
    id: 4,
    entreprise: "Pixelia",
    titre: "Ingénieur data",
    ville: "Paris",
    url: "https://example.com/pixelia/1",
    texte: "Nous cherchons un ingénieur data.\nPython, SQL.",
    texte_partiel: false,
    etat_adequation: "terminee",
    a_l_aveugle: false,
    adequation: {
      score: 72,
      verdict: "postuler_sous_condition",
      condition: "que le télétravail soit possible",
      synthese: "Un poste qui colle.",
      alerte_immediate: true,
      criteres: [],
      eliminations: [],
    },
    decision: null,
    label: null,
    dossier: null,
    entreprise_cible: null,
    ...reste,
  };
}

beforeEach(() => {
  faux.fiche = null;
  faux.appels = [];
});

afterEach(() => {
  vi.useRealTimers();
});

describe("fiche de l'Offre", () => {
  it("montre l'Offre, son Adéquation, son texte et son lien", async () => {
    faux.fiche = fiche();
    await afficher("/offres/4");

    expect(await screen.findByRole("heading", { name: "Pixelia" })).toBeInTheDocument();
    expect(screen.getByText("Alerte immédiate")).toBeInTheDocument();
    expect(screen.getByText(/que le télétravail soit possible/)).toBeInTheDocument();
    expect(screen.getByText(/Nous cherchons un ingénieur data/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Voir l'Offre en ligne/ })).toHaveAttribute(
      "href",
      "https://example.com/pixelia/1",
    );
  });

  it("ouvrir sa page le dit à l'app, au clic comme au clic du milieu", async () => {
    faux.fiche = fiche();
    await afficher("/offres/4");
    const lien = await screen.findByRole("link", { name: /Voir l'Offre en ligne/ });
    expect(faux.appels).toEqual([]);

    await userEvent.click(lien);
    await waitFor(() => expect(faux.appels).toEqual(["/api/offres/4/ouverture"]));
    await userEvent.pointer({ keys: "[MouseMiddle]", target: lien });
    await waitFor(() => expect(faux.appels).toHaveLength(2));
  });

  it("une Offre d'alerte à l'aveugle ne montre ni Adéquation ni geste, et renvoie au Tri", async () => {
    faux.fiche = fiche({ a_l_aveugle: true, adequation: null });
    await afficher("/offres/4");

    expect(await screen.findByRole("heading", { name: "Pixelia" })).toBeInTheDocument();

    expect(screen.getByText(/attend votre Label/)).toBeInTheDocument();
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Je postule" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Donner mon Label au Tri" })).toBeInTheDocument();
  });

  it("sans texte, la fiche d'une Offre à l'aveugle dit de la lire d'abord", async () => {
    faux.fiche = fiche({ a_l_aveugle: true, adequation: null, texte: null });
    await afficher("/offres/4");

    expect(await screen.findByText(/n'a aucun texte/)).toBeInTheDocument();
    expect(screen.queryByText(/go ou no-go d'abord/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "La retrouver au Tri" })).toBeInTheDocument();
  });

  it("le Verdict, le score et les Appréciations de la fiche sont colorés", async () => {
    faux.fiche = fiche({
      adequation: {
        ...fiche().adequation!,
        criteres: [
          {
            critere: "stack",
            appreciation: "coince",
            justification: "Rien en commun.",
            citations_offre: [],
            citations_fiches_projet: [],
          },
        ],
      },
    });
    await afficher("/offres/4");

    expect(await screen.findByLabelText("Score")).toHaveClass("text-verdict-condition");
    expect(screen.getByText("Postuler à condition que…")).toHaveClass("text-verdict-condition");
    expect(screen.getByText("Coince")).toHaveClass("text-appreciation-coince");
  });

  it("une Offre à l'aveugle non dévoilée n'a aucune couleur sur sa fiche", async () => {
    faux.fiche = fiche({ a_l_aveugle: true, adequation: null });
    const { container } = await afficher("/offres/4");

    await screen.findByRole("heading", { name: "Pixelia" });

    expectSansCouleur(container);
  });

  it("une Offre à l'aveugle munie d'une Adéquation n'en montre rien : ni alerte, ni score, ni Verdict", async () => {
    // Le backend ne l'envoie pas ; la fiche se garde elle-même de la montrer.
    faux.fiche = fiche({ a_l_aveugle: true });
    const { container } = await afficher("/offres/4");

    await screen.findByRole("heading", { name: "Pixelia" });

    expect(screen.queryByText("Alerte immédiate")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    expect(screen.queryByText("Postuler à condition que…")).not.toBeInTheDocument();
    expect(screen.queryByText(/Un poste qui colle/)).not.toBeInTheDocument();
    expectSansCouleur(container);
  });

  it("une Offre écartée montre son Label et son motif, sans les gestes", async () => {
    faux.fiche = fiche({
      decision: "ecartee",
      label: { valeur: "no_go", motif: "lieu", note: "trop loin" },
    });
    await afficher("/offres/4");

    expect(await screen.findByText(/Pas intéressé · Lieu · trop loin/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Je postule" })).not.toBeInTheDocument();
  });

  it("une Offre gardée pour plus tard se décide depuis sa fiche", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    faux.fiche = fiche({ decision: "plus_tard" });
    await afficher("/offres/4");

    await user.click(await screen.findByRole("button", { name: "Je postule" }));
    expect(screen.getByRole("status")).toHaveTextContent(/Je postule · Pixelia/);
    await act(() => vi.advanceTimersByTimeAsync(5000));

    await waitFor(() => expect(faux.appels).toEqual(["/api/candidatures"]));
    expect(await screen.findByRole("link", { name: "Voir la Candidature" })).toHaveAttribute(
      "href",
      "/candidatures?dossier=Pixelia_2026-12-03",
    );
  });

  it("une Offre qui a déjà sa Candidature y mène, sans « Je postule »", async () => {
    faux.fiche = fiche({ dossier: "Pixelia_2026-11-20" });
    await afficher("/offres/4");

    expect(await screen.findByRole("link", { name: "Voir la Candidature" })).toHaveAttribute(
      "href",
      "/candidatures?dossier=Pixelia_2026-11-20",
    );
    expect(screen.queryByRole("button", { name: "Je postule" })).not.toBeInTheDocument();
  });

  it.each([
    ["en_cours", "Adéquation en cours"],
    ["absente", "Pas encore évaluée"],
  ] as const)(
    "une Offre à l'Adéquation %s montre où elle en est, sans score",
    async (etat, texte) => {
      faux.fiche = fiche({ etat_adequation: etat, adequation: null });
      await afficher("/offres/4");

      expect(await screen.findByText(texte)).toBeInTheDocument();
      expect(screen.getByText(/Nous cherchons un ingénieur data/)).toBeInTheDocument();
      expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    },
  );

  it("une Offre d'une Entreprise cible propose de l'en retirer, d'un geste", async () => {
    const user = userEvent.setup();
    faux.fiche = fiche({ entreprise_cible: "Pixelia" });
    await afficher("/offres/4");

    await user.click(await screen.findByRole("button", { name: "Retirer des Entreprises cibles" }));

    await waitFor(() =>
      expect(faux.appels).toEqual(["/api/offres/4/retirer-des-entreprises-cibles"]),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Retirer des Entreprises cibles" }),
      ).not.toBeInTheDocument(),
    );
  });

  it("une Offre hors des Entreprises cibles ne propose aucun retrait", async () => {
    faux.fiche = fiche();
    await afficher("/offres/4");

    expect(await screen.findByRole("heading", { name: "Pixelia" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retirer des Entreprises cibles" }),
    ).not.toBeInTheDocument();
  });

  it("une Offre inconnue le dit, et qu'elle a pu être fusionnée (ancien lien, #153)", async () => {
    await afficher("/offres/99");

    expect(await screen.findByText(/Offre inconnue/)).toHaveTextContent(
      "Elle a peut-être été fusionnée",
    );
  });
});
