import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher, expectSansCouleur } from "@/test-utils";

type Offre = components["schemas"]["OffreDuTri"];

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  pile: [] as Offre[],
  aLire: [] as number[],
  plusTard: [] as Offre[],
  nbPasser: 0,
  nbEliminees: 0,
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
  refuser: null as null | { statut: number; detail: string },
  fiches: {} as Record<number, { adequation: Offre["adequation"] }>,
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    const corps = requete.method === "POST" ? await requete.json().catch(() => null) : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    if (requete.method === "POST" && faux.refuser) {
      return Response.json({ detail: faux.refuser.detail }, { status: faux.refuser.statut });
    }
    if (requete.method === "POST" && chemin === "/api/candidatures") {
      return Response.json(
        { dossier: "x", offre_id: (corps as { offre_id: number }).offre_id },
        { status: 201 },
      );
    }
    if (requete.method === "POST") return new Response(null, { status: 204 });
    const fiche = chemin.match(/^\/api\/offres\/(\d+)$/);
    if (fiche) return Response.json(faux.fiches[Number(fiche[1])]);
    return Response.json({
      pile: faux.pile,
      a_lire: faux.aLire,
      plus_tard: faux.plusTard,
      nb_passer: faux.nbPasser,
      nb_eliminees: faux.nbEliminees,
    });
  };
  return { api: creerClient(fetchFaux) };
});

type Adequation = NonNullable<Offre["adequation"]>;

function offre(id: number, entreprise: string, reste: Partial<Adequation> = {}): Offre {
  return {
    id,
    entreprise,
    titre: "Ingénieur data",
    ville: "Paris",
    url: `https://example.com/${entreprise.toLowerCase()}/1`,
    texte: `Offre de ${entreprise} : Python, SQL.`,
    texte_partiel: false,
    publiee_le: null,
    publiee_le_approximative: false,
    a_l_aveugle: false,
    adequation: {
      score: 72,
      verdict: "postuler",
      condition: null,
      synthese: `Un poste qui colle, chez ${entreprise}.`,
      alerte_immediate: false,
      criteres: [
        {
          critere: "stack",
          appreciation: "colle",
          justification: "Python et SQL au quotidien.",
          citations_offre: ["Python, SQL"],
          citations_fiches_projet: [],
        },
      ],
      eliminations: [],
      ...reste,
    },
  };
}

const ecrits = () => faux.appels.filter((a) => a.methode === "POST");

/** Horloge factice : le toast « Annuler » retient l'écriture 5 s. */
function horlogeFactice() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
}

afterEach(() => {
  vi.useRealTimers();
});

beforeEach(() => {
  faux.pile = [];
  faux.aLire = [];
  faux.plusTard = [];
  faux.nbPasser = 0;
  faux.nbEliminees = 0;
  faux.appels = [];
  faux.refuser = null;
  faux.fiches = {};
});

describe("pile de Tri", () => {
  it("présente la première Offre avec son Adéquation dépliée et la jauge de progression", async () => {
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText("72")).toBeInTheDocument();
    expect(within(carte).getByText("Postuler")).toBeInTheDocument();
    expect(within(carte).getByText(/Python et SQL au quotidien/)).toBeInTheDocument();
    expect(within(carte).getByText(/« Python, SQL »/)).toBeInTheDocument();
    expect(screen.queryByRole("article", { name: /Cobaltix/ })).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "0 sur 2");
    expect(screen.getByText("0/2")).toBeVisible();
  });
});

describe("date de publication", () => {
  /** L'horloge du navigateur, à l'heure de Paris ; les minuteries restent réelles. */
  const maintenant = (iso: string) => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(iso));
  };

  it("la carte dit depuis combien de jours l'Offre est publiée", async () => {
    maintenant("2026-12-24T09:00:00+01:00");
    faux.pile = [{ ...offre(1, "Pixelia"), publiee_le: "2026-12-12" }];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText("publiée il y a 12 jours")).toBeInTheDocument();
  });

  it("la date déduite d'une ancienneté Indeed est signalée approximative", async () => {
    maintenant("2026-12-24T09:00:00+01:00");
    faux.pile = [
      { ...offre(1, "Pixelia"), publiee_le: "2026-12-12", publiee_le_approximative: true },
    ];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText("publiée il y a ~12 jours")).toBeInTheDocument();
  });

  it("les jours se comptent à l'heure de Paris", async () => {
    // 23 h 30 UTC le 23 : déjà le 24 à Paris.
    maintenant("2026-12-23T23:30:00Z");
    faux.pile = [{ ...offre(1, "Pixelia"), publiee_le: "2026-12-23" }];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText("publiée hier")).toBeInTheDocument();
  });

  it("chaque Offre de « Plus tard » donne aussi sa date de publication", async () => {
    maintenant("2026-12-24T09:00:00+01:00");
    faux.plusTard = [{ ...offre(7, "Ondalis"), publiee_le: "2026-12-04" }];
    await afficher("/tri");

    const liste = await screen.findByRole("list", { name: "Plus tard" });

    expect(within(liste).getByText("publiée il y a 20 jours")).toBeInTheDocument();
  });

  it("une date inconnue ne s'affiche pas", async () => {
    maintenant("2026-12-24T09:00:00+01:00");
    faux.pile = [offre(1, "Pixelia")];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).queryByText(/publiée/)).not.toBeInTheDocument();
  });
});

describe("couleur du Verdict", () => {
  it("le score et le Verdict de la carte prennent la couleur du Verdict, le libellé restant écrit", async () => {
    faux.pile = [offre(1, "Pixelia", { verdict: "postuler" })];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByLabelText("Score")).toHaveClass("text-verdict-postuler");
    expect(within(carte).getByText("Postuler")).toHaveClass("text-verdict-postuler");
  });

  it.each([
    ["postuler_sous_condition", "Postuler à condition que…", "text-verdict-condition"],
    ["passer", "Passer", "text-verdict-passer"],
  ] as const)("le Verdict « %s » est ambre ou rouge", async (verdict, libelle, classe) => {
    faux.pile = [offre(1, "Pixelia", { verdict })];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByLabelText("Score")).toHaveClass(classe);
    expect(within(carte).getByText(libelle)).toHaveClass(classe);
  });

  it("chaque Critère pondéré est coloré selon son Appréciation, libellé écrit", async () => {
    const critere = (
      nom: "stack" | "ambition" | "trajet",
      appreciation: "colle" | "inconnu" | "coince",
    ) => ({
      critere: nom,
      appreciation,
      justification: "…",
      citations_offre: [],
      citations_fiches_projet: [],
    });
    faux.pile = [
      offre(1, "Pixelia", {
        criteres: [
          critere("stack", "colle"),
          critere("ambition", "inconnu"),
          critere("trajet", "coince"),
        ],
      }),
    ];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText("Colle")).toHaveClass("text-appreciation-colle");
    expect(within(carte).getByText("Inconnu")).toHaveClass("text-appreciation-inconnu");
    expect(within(carte).getByText("Coince")).toHaveClass("text-appreciation-coince");
  });
});

describe("couleur du Verdict dans la liste de la pile", () => {
  it("le score de chaque Offre y prend la couleur de son Verdict", async () => {
    faux.pile = [
      offre(1, "Pixelia", { verdict: "postuler", score: 81 }),
      offre(2, "Cobaltix", { verdict: "passer", score: 12 }),
    ];
    await afficher("/tri", 1280);

    const liste = await screen.findByRole("list", { name: "Pile" });

    expect(within(liste).getByText("81")).toHaveClass("text-verdict-postuler");
    expect(within(liste).getByText("12")).toHaveClass("text-verdict-passer");
  });

  it("une Offre à l'aveugle n'a ni score, ni Verdict, ni couleur, même munie d'une Adéquation", async () => {
    // Le backend ne l'envoie pas ; l'interface se garde elle-même de la montrer.
    faux.pile = [
      { ...offre(1, "Pixelia", { verdict: "passer", score: 12 }), a_l_aveugle: true },
      offre(2, "Cobaltix", { verdict: "postuler", score: 81 }),
    ];
    await afficher("/tri", 1280);

    const carte = await screen.findByRole("article", { name: /Pixelia/ });
    const liste = screen.getByRole("list", { name: "Pile" });

    expect(within(carte).queryByLabelText("Score")).not.toBeInTheDocument();
    expect(within(carte).queryByText("Passer")).not.toBeInTheDocument();
    expect(within(liste).queryByText("12")).not.toBeInTheDocument();
    expectSansCouleur(carte);
    expectSansCouleur(within(liste).getByRole("button", { name: /Pixelia/ }));
    // Les autres Offres de la liste gardent leur couleur.
    expect(within(liste).getByText("81")).toHaveClass("text-verdict-postuler");
  });

  it("une fois dévoilée, l'Offre à l'aveugle prend la couleur de son Verdict", async () => {
    const user = horlogeFactice();
    faux.pile = [{ ...offre(1, "Pixelia", { verdict: "passer", score: 12 }), a_l_aveugle: true }];
    faux.fiches[1] = {
      adequation: offre(1, "Pixelia", { verdict: "passer", score: 12 }).adequation,
    };
    await afficher("/tri", 1280);

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await act(() => vi.advanceTimersByTimeAsync(5100));

    const carte = await screen.findByRole("article", { name: /Pixelia/ });
    expect(await within(carte).findByLabelText("Score")).toHaveClass("text-verdict-passer");
    expect(within(carte).getByText("Passer")).toHaveClass("text-verdict-passer");
    expect(within(screen.getByRole("list", { name: "Pile" })).getByText("12")).toHaveClass(
      "text-verdict-passer",
    );
  });

  it("une pastille donne le Verdict d'une Offre sans score, avec son libellé", async () => {
    faux.pile = [
      offre(1, "Pixelia", { verdict: "passer", score: null }),
      { ...offre(2, "Cobaltix", { verdict: "passer", score: null }), a_l_aveugle: true },
    ];
    await afficher("/tri", 1280);

    const liste = await screen.findByRole("list", { name: "Pile" });

    expect(within(liste).getByRole("img", { name: "Verdict : Passer" })).toHaveClass(
      "bg-verdict-passer",
    );
    expect(within(liste).getAllByRole("img")).toHaveLength(1);
  });
});

describe("gestes et annulation", () => {
  it("« Pas intéressé » passe à l'Offre suivante et n'écrit qu'après les 5 s du toast", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia", { verdict: "postuler_sous_condition" }), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Pas intéressé" }));

    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Pas intéressé · Pixelia/);
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "1 sur 2");
    expect(screen.getByText("1/2")).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(4900));
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(200));
    await waitFor(() =>
      expect(ecrits()).toEqual([{ methode: "POST", chemin: "/api/offres/1/ecarter", corps: {} }]),
    );
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("« Annuler » remet l'Offre en tête de pile sans rien écrire", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Je postule" }));
    await user.click(screen.getByRole("button", { name: "Annuler" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "0 sur 2");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(ecrits()).toEqual([]);
  });

  it("un nouveau geste écrit aussitôt le précédent ; « Je postule » crée la Candidature", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Je postule" }));
    await user.click(await screen.findByRole("button", { name: "Je vois plus tard" }));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        {
          methode: "POST",
          chemin: "/api/candidatures",
          corps: expect.objectContaining({ offre_id: 1 }),
        },
      ]),
    );
    expect(screen.getByRole("status")).toHaveTextContent(/Je vois plus tard · Cobaltix/);
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() => expect(ecrits().map((a) => a.chemin)).toContain("/api/offres/2/plus-tard"));
  });

  it("écarter une Offre au Verdict « postuler » demande un motif facultatif", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Pas intéressé" }));
    const dialogue = screen.getByRole("dialog", { name: /motif/i });
    await user.click(within(dialogue).getByRole("radio", { name: "Lieu" }));
    await user.type(within(dialogue).getByLabelText(/Précision/), "trop loin");
    await user.click(within(dialogue).getByRole("button", { name: "Écarter" }));
    await act(() => vi.advanceTimersByTimeAsync(5000));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        {
          methode: "POST",
          chemin: "/api/offres/1/ecarter",
          corps: { motif: "lieu", note: "trop loin" },
        },
      ]),
    );
  });

  it("toute Offre écartée peut recevoir un motif depuis le toast, sans bloquer le geste", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia", { verdict: "postuler_sous_condition" }), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Pas intéressé" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(
      within(screen.getByRole("status")).getByRole("button", { name: "Ajouter un motif" }),
    );
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(ecrits()).toEqual([]); // le toast attend le motif
    await user.click(screen.getByRole("radio", { name: "Contrat" }));
    await user.click(screen.getByRole("button", { name: "Écarter" }));
    expect(screen.getByRole("status")).toHaveTextContent(/Pas intéressé · Pixelia/);
    await act(() => vi.advanceTimersByTimeAsync(5000));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        { methode: "POST", chemin: "/api/offres/1/ecarter", corps: { motif: "contrat" } },
      ]),
    );
    expect(screen.getByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
  });

  it("« Je vois plus tard » renvoie l'Offre en fin de pile pendant la séance", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Je vois plus tard" }));
    expect(screen.getByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Je postule" }));

    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
    expect(screen.getByText("1/2")).toBeVisible();
  });

  it("le motif peut rester vide, et « Retour » laisse l'Offre en place", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Pas intéressé" }));
    await user.click(screen.getByRole("button", { name: "Retour" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Pas intéressé" }));
    await user.click(screen.getByRole("button", { name: "Écarter" }));
    await act(() => vi.advanceTimersByTimeAsync(5000));
    await waitFor(() =>
      expect(ecrits()).toEqual([{ methode: "POST", chemin: "/api/offres/1/ecarter", corps: {} }]),
    );
  });
});

describe("écriture refusée", () => {
  it("l'Offre revient dans la pile et le refus de l'API s'affiche", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    faux.refuser = {
      statut: 409,
      detail: "cette Offre a déjà sa Candidature : Pixelia_2026-12-01",
    };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Je postule" }));
    await act(() => vi.advanceTimersByTimeAsync(5000));

    expect(await screen.findByRole("alert")).toHaveTextContent("déjà sa Candidature");
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
  });
});

describe("fin de pile", () => {
  it("les Offres « passer » ou éliminées sont seulement comptées", async () => {
    faux.pile = [offre(1, "Pixelia")];
    faux.nbPasser = 3;
    faux.nbEliminees = 2;
    await afficher("/tri");

    expect(await screen.findByText(/3 à passer · 2 éliminées/)).toBeInTheDocument();
  });

  it("une fois la pile vide, la liste « Plus tard » mène à la fiche de chaque Offre", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia")];
    faux.plusTard = [offre(7, "Ondalis")];
    await afficher("/tri");

    expect(screen.queryByRole("heading", { name: "Plus tard" })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Je vois plus tard" }));
    // En fin de pile, elle revient aussitôt : une seconde fois, elle passe dans « Plus tard ».
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Je vois plus tard" }));

    expect(await screen.findByText("La pile est vide.")).toBeInTheDocument();
    const liste = screen.getByRole("list", { name: "Plus tard" });
    expect(within(liste).getByRole("link", { name: /Ondalis/ })).toHaveAttribute(
      "href",
      "/offres/7",
    );
    expect(within(liste).getByRole("link", { name: /Pixelia/ })).toHaveAttribute(
      "href",
      "/offres/1",
    );
  });
});

const PC = 1280;

describe("sur PC", () => {
  it("la pile est une liste à gauche et le détail, avec le texte de l'Offre, à droite", async () => {
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri", PC);

    const liste = await screen.findByRole("list", { name: "Pile" });
    expect(within(liste).getAllByRole("listitem")).toHaveLength(2);
    const detail = screen.getByRole("article", { name: /Pixelia/ });
    expect(within(detail).getByText("Offre de Pixelia : Python, SQL.")).toBeInTheDocument();

    await userEvent.click(within(liste).getByRole("button", { name: /Cobaltix/ }));
    expect(screen.getByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
  });

  it("J et K passent d'une Offre à l'autre", async () => {
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await userEvent.keyboard("j");
    expect(screen.getByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    await userEvent.keyboard("j");
    expect(screen.getByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    await userEvent.keyboard("k");
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
  });

  it("X, L et P font les trois gestes sur l'Offre affichée", async () => {
    const user = horlogeFactice();
    faux.pile = [
      offre(1, "Pixelia", { verdict: "postuler_sous_condition" }),
      offre(2, "Cobaltix"),
      offre(3, "Brumeval"),
    ];
    await afficher("/tri", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await user.keyboard("x");
    expect(screen.getByRole("status")).toHaveTextContent(/Pas intéressé · Pixelia/);
    await user.keyboard("l");
    expect(screen.getByRole("status")).toHaveTextContent(/Je vois plus tard · Cobaltix/);
    await user.keyboard("p");
    expect(screen.getByRole("status")).toHaveTextContent(/Je postule · Brumeval/);
    await act(() => vi.advanceTimersByTimeAsync(5000));

    await waitFor(() =>
      expect(ecrits().map((a) => a.chemin)).toEqual([
        "/api/offres/1/ecarter",
        "/api/offres/2/plus-tard",
        "/api/candidatures",
      ]),
    );
  });

  it("X sur une Offre au Verdict « postuler » ouvre le motif, où les lettres s'écrivent", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await user.keyboard("x");
    await user.keyboard("plj");

    expect(screen.getByLabelText(/Précision/)).toHaveValue("plj");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});

describe("Offre d'alerte à l'aveugle", () => {
  /** L'Offre tirée au sort : ni Adéquation, ni rien qui la trahisse. */
  const aveugle = (id: number, entreprise: string): Offre => ({
    ...offre(id, entreprise),
    a_l_aveugle: true,
    adequation: null,
  });

  it("montre le texte et un seul choix, go ou no-go, sans score ni Verdict ni geste du Tri", async () => {
    faux.pile = [aveugle(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/tri");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText(/Offre de Pixelia : Python, SQL/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeVisible();
    expect(screen.getByRole("button", { name: "No-go" })).toBeVisible();
    for (const interdit of ["Je postule", "Pas intéressé", "Je vois plus tard"]) {
      expect(screen.queryByRole("button", { name: interdit })).not.toBeInTheDocument();
    }
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    expect(
      screen.queryByText(/Postuler|Alerte immédiate|Python et SQL au quotidien/),
    ).not.toBeInTheDocument();
  });

  it("le go s'écrit après le toast Annuler comme Label, puis l'Adéquation s'affiche", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    faux.fiches[1] = { adequation: offre(1, "Pixelia", { score: 87 }).adequation };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Go" }));

    expect(screen.getByRole("status")).toHaveTextContent(/Go · Pixelia/);
    expect(screen.getByRole("button", { name: "Go" })).toBeDisabled();
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(5100));
    const carte = await screen.findByRole("article", { name: /Pixelia/ });
    expect(await within(carte).findByText("87")).toBeInTheDocument();
    expect(within(carte).getByText("Postuler")).toBeInTheDocument();
    expect(ecrits()).toEqual([
      { methode: "POST", chemin: "/api/labels/1", corps: { valeur: "go" } },
    ]);
    expect(screen.getByRole("button", { name: "Je postule" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Go" })).not.toBeInTheDocument();
  });

  it("« Annuler » retire le geste sans rien écrire et l'Offre reste à l'aveugle", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await user.click(screen.getByRole("button", { name: "Annuler" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(ecrits()).toEqual([]);
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
  });

  it("le no-go reçoit son motif facultatif depuis le toast avant d'être écrit", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    faux.fiches[1] = {
      adequation: offre(1, "Pixelia", { score: 31, verdict: "passer" }).adequation,
    };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "No-go" }));
    await user.click(screen.getByRole("button", { name: "Ajouter un motif" }));
    await user.click(screen.getByText("Lieu", { exact: true }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "No-go" }));
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByText("31")).toBeInTheDocument();
    expect(ecrits()).toEqual([
      { methode: "POST", chemin: "/api/labels/1", corps: { valeur: "no_go", motif: "lieu" } },
    ]);
  });

  it("G et N sont les raccourcis du Label d'une Offre à l'aveugle, pas X, L ni P", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    await afficher("/tri", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await user.keyboard("xlp");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    await user.keyboard("g");

    expect(screen.getByRole("status")).toHaveTextContent(/Go · Pixelia/);
  });

  it("un second Label pendant le délai remplace le premier : un seul POST, avec la dernière valeur", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    faux.fiches[1] = {
      adequation: offre(1, "Pixelia", { score: 31, verdict: "passer" }).adequation,
    };
    await afficher("/tri", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await user.keyboard("g");
    await user.keyboard("n");
    expect(screen.getByRole("status")).toHaveTextContent(/No-go · Pixelia/);
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await within(screen.getByRole("article")).findByText("31")).toBeInTheDocument();
    expect(ecrits()).toEqual([
      { methode: "POST", chemin: "/api/labels/1", corps: { valeur: "no_go" } },
    ]);
  });

  it("un 409 « déjà son Label » relit la fiche et dévoile l'Offre au lieu de la bloquer", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    faux.fiches[1] = { adequation: offre(1, "Pixelia", { score: 66 }).adequation };
    faux.refuser = { statut: 409, detail: "Cette Offre a déjà son Label" };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByText("66")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("un refus de l'API garde l'Offre à l'aveugle et affiche l'erreur", async () => {
    const user = horlogeFactice();
    faux.pile = [aveugle(1, "Pixelia")];
    faux.refuser = { statut: 422, detail: "Label incohérent" };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByRole("alert")).toHaveTextContent("Label incohérent");
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
  });
});

describe("Offre au texte incomplet", () => {
  const ouvrir = () => screen.queryByRole("link", { name: "Ouvrir l'Offre" });
  const extrait = { texte: "Un extrait…", texte_partiel: true };

  it("à l'aveugle : se complète en l'ouvrant, go et no-go restant possibles", async () => {
    faux.pile = [{ ...offre(1, "Pixelia"), ...extrait, a_l_aveugle: true, adequation: null }];
    await afficher("/tri");

    expect(await screen.findByText(/n'est qu'un extrait/)).toBeInTheDocument();
    expect(ouvrir()).toHaveAttribute("href", "https://example.com/pixelia/1");
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
  });

  it("à l'aveugle : « Texte indisponible » la sort aussi, même sans page à ouvrir", async () => {
    const user = horlogeFactice();
    faux.pile = [
      { ...offre(1, "Pixelia"), ...extrait, url: null, a_l_aveugle: true, adequation: null },
    ];
    faux.fiches[1] = { adequation: offre(1, "Pixelia", { score: 58 }).adequation };
    await afficher("/tri");

    await user.click(await screen.findByRole("button", { name: "Texte indisponible" }));
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByText("58")).toBeInTheDocument();
    expect(ecrits().map((a) => a.chemin)).toEqual(["/api/labels/1/texte-indisponible"]);
  });

  it.each([
    ["un extrait", extrait, /n'est qu'un extrait/],
    ["aucun texte", { texte: null }, /n'a aucun texte/],
  ])("ordinaire, avec %s : s'ouvre aussi, avec les gestes du Tri", async (_, reste, message) => {
    faux.pile = [{ ...offre(1, "Pixelia"), ...reste }];
    await afficher("/tri");

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(ouvrir()).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Je postule" })).toBeEnabled();
  });

  it("rien de tout cela avec un texte complet, ou sans page à ouvrir", async () => {
    faux.pile = [offre(1, "Pixelia")];
    const { unmount } = await afficher("/tri");
    await screen.findByRole("article");
    expect(ouvrir()).not.toBeInTheDocument();
    unmount();

    faux.pile = [{ ...offre(1, "Pixelia"), ...extrait, url: null }];
    await afficher("/tri");
    await screen.findByRole("article");
    expect(ouvrir()).not.toBeInTheDocument();
    expect(screen.queryByText(/n'est qu'un extrait/)).not.toBeInTheDocument();
  });
});

describe("Offre à l'aveugle sans aucun texte", () => {
  const sansTexte = (reste: Partial<Offre> = {}): Offre => ({
    ...offre(1, "Pixelia"),
    a_l_aveugle: true,
    adequation: null,
    texte: null,
    ...reste,
  });
  const indisponible = () => screen.findByRole("button", { name: "Texte indisponible" });
  const sansLabel = () => {
    for (const name of ["Go", "No-go"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  };

  it("demande sa lecture, avec le lien vers sa page, sans go ni no-go", async () => {
    faux.pile = [sansTexte()];
    await afficher("/tri");

    expect(await indisponible()).toBeEnabled();
    expect(screen.getByText(/n'a aucun texte/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ouvrir l'Offre" })).toHaveAttribute(
      "href",
      "https://example.com/pixelia/1",
    );
    expect(screen.getByText(/La lecture se fait sur PC/)).toBeInTheDocument();
    sansLabel();
    expect(screen.queryByRole("button", { name: "Je postule" })).not.toBeInTheDocument();
  });

  it("ni G ni N ni les touches du Tri n'y font rien", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte()];
    await afficher("/tri", PC);
    await indisponible();

    await user.keyboard("gnxlp");
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(ecrits()).toEqual([]);
    expect(screen.queryByText(/G : go/)).not.toBeInTheDocument();
  });

  it("sa carte ne se glisse pas, celle qui a un texte si", async () => {
    faux.pile = [sansTexte()];
    const { unmount } = await afficher("/tri");
    const glissable = /cursor-grab/;
    expect((await screen.findByRole("article")).className).not.toMatch(glissable);
    unmount();

    faux.pile = [sansTexte({ texte: "Un extrait…" })];
    await afficher("/tri");
    expect((await screen.findByRole("article")).className).toMatch(glissable);
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Texte indisponible" })).not.toBeInTheDocument();
  });

  it("sans URL, seul « Texte indisponible » est proposé", async () => {
    faux.pile = [sansTexte({ url: null })];
    await afficher("/tri");

    expect(await indisponible()).toBeEnabled();
    expect(screen.queryByRole("link", { name: "Ouvrir l'Offre" })).not.toBeInTheDocument();
    expect(screen.queryByText(/La lecture se fait sur PC/)).not.toBeInTheDocument();
    sansLabel();
  });

  it("« Texte indisponible » s'écrit après le toast, puis l'Adéquation s'affiche", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte()];
    faux.fiches[1] = { adequation: offre(1, "Pixelia", { score: 58 }).adequation };
    await afficher("/tri");

    await user.click(await indisponible());

    expect(screen.getByRole("status")).toHaveTextContent(/Texte indisponible · Pixelia/);
    expect(screen.queryByRole("button", { name: "Ajouter un motif" })).not.toBeInTheDocument();
    expect(await indisponible()).toBeDisabled();
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(5100));
    expect(await screen.findByText("58")).toBeInTheDocument();
    expect(ecrits().map((a) => a.chemin)).toEqual(["/api/labels/1/texte-indisponible"]);
    expect(screen.getByRole("button", { name: "Je postule" })).toBeVisible();
  });

  it("une fois sortie, elle reste dévoilée quand on quitte le Tri puis qu'on y revient", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte()];
    faux.fiches[1] = { adequation: offre(1, "Pixelia", { score: 58 }).adequation };
    const { router } = await afficher("/tri");
    await user.click(await indisponible());

    // Quitter la page écrit le geste sans attendre la fin du toast.
    await act(() => router.navigate({ to: "/reglages" }));
    await waitFor(() => expect(ecrits()).toHaveLength(1));
    await act(() => router.navigate({ to: "/tri" }));

    expect(await screen.findByText("58")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Texte indisponible" })).not.toBeInTheDocument();
  });

  it("« Annuler » retire « Texte indisponible » sans rien écrire", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte()];
    await afficher("/tri");

    await user.click(await indisponible());
    await user.click(screen.getByRole("button", { name: "Annuler" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(ecrits()).toEqual([]);
    expect(await indisponible()).toBeEnabled();
  });

  it("un refus s'affiche, même en 409, et la pile est relue", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte()];
    faux.refuser = { statut: 409, detail: "Cette Offre a un texte : go ou no-go" };
    await afficher("/tri");

    await user.click(await indisponible());
    faux.pile = [sansTexte({ texte: "Le texte, posé entre-temps." })];
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByRole("alert")).toHaveTextContent("Cette Offre a un texte");
    expect(await screen.findByText("Le texte, posé entre-temps.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
  });
});

describe("file « À lire »", () => {
  const FILE = "/tri?file=a_lire";
  const carte = (nom: RegExp) => screen.findByRole("article", { name: nom });
  const suivante = () => screen.getByRole("button", { name: "Suivante" });

  beforeEach(() => {
    // Dans la pile, l'ordre n'est pas celui de la file.
    const sousCondition = { verdict: "postuler_sous_condition" } as const;
    faux.pile = [
      offre(1, "Pixelia"),
      offre(2, "Cobaltix", sousCondition),
      offre(3, "Brumeval", sousCondition),
    ];
    faux.aLire = [3, 2];
  });

  it("le Tri montre le nombre d'Offres à lire et y mène, la pile restant entière", async () => {
    await afficher("/tri");

    await carte(/Pixelia/);
    expect(screen.getByText("0/3")).toBeVisible();
    expect(screen.queryByRole("button", { name: "Suivante" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "À lire : 2" }));

    expect(await carte(/Brumeval/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Retour à la pile" }));
    expect(await carte(/Pixelia/)).toBeInTheDocument();
  });

  it("« Ouvrir l'Offre » dit à l'app laquelle est ouverte", async () => {
    await afficher(FILE);
    await carte(/Brumeval/);

    await userEvent.click(screen.getByRole("link", { name: "Ouvrir l'Offre" }));

    await waitFor(() => expect(ecrits()).toHaveLength(1));
    expect(ecrits()[0].chemin).toMatch(/^\/api\/offres\/\d+\/ouverture$/);
  });

  it("« Suivante » parcourt la file dans l'ordre, puis revient à la première", async () => {
    await afficher(FILE);

    await carte(/Brumeval/);
    expect(screen.getByText("Offre 1 sur 2")).toBeInTheDocument();
    const lien = screen.getByRole("link", { name: "Ouvrir l'Offre" });
    expect(lien).toHaveAttribute("href", "https://example.com/brumeval/1");
    expect(lien).toHaveAttribute("target", "_blank");
    expect(ecrits()).toEqual([]);

    await userEvent.click(suivante());
    await carte(/Cobaltix/);
    expect(screen.getByText("Offre 2 sur 2")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ouvrir l'Offre" })).toHaveAttribute(
      "href",
      "https://example.com/cobaltix/1",
    );

    await userEvent.click(suivante());
    await carte(/Brumeval/);
    expect(ecrits()).toEqual([]);
  });

  it("la file vide a son message", async () => {
    faux.aLire = [];
    await afficher(FILE);

    expect(await screen.findByText("Aucune Offre à lire.")).toBeVisible();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
  });

  it("hors du panneau, dit où se fait la lecture, sans bouton pour lire", async () => {
    await afficher(FILE);

    await carte(/Brumeval/);
    expect(screen.getByText(/La lecture se fait sur PC, avec l'extension/)).toBeVisible();
    expect(screen.queryByRole("button", { name: /Lire/ })).not.toBeInTheDocument();
  });

  it("sur PC, la liste est celle de la file, et le clavier n'y fait que se déplacer et écarter", async () => {
    await afficher(FILE, 1280);
    await carte(/Brumeval/);

    const liste = screen.getByRole("list", { name: "À lire" });
    expect(within(liste).getAllByRole("button")).toHaveLength(2);
    await userEvent.keyboard("p");
    await userEvent.keyboard("l");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    await userEvent.keyboard("j");
    await carte(/Cobaltix/);
    await userEvent.keyboard("x");
    expect(await screen.findByRole("status")).toHaveTextContent("Pas intéressé · Cobaltix");
  });

  it("annuler un geste de la pile ne déplace pas la file quand l'Offre n'en est pas", async () => {
    await afficher("/tri");
    await carte(/Pixelia/);
    await userEvent.click(screen.getByRole("button", { name: "Je vois plus tard" }));
    await userEvent.click(screen.getByRole("link", { name: "À lire : 2" }));
    await carte(/Brumeval/);
    await userEvent.click(suivante());
    await carte(/Cobaltix/);

    await userEvent.click(screen.getByRole("button", { name: "Annuler" }));

    expect(screen.getByText("Offre 2 sur 2")).toBeInTheDocument();
  });

  it("« Écarter » y marche comme ailleurs : annulable, puis écrit, hors de la file et de la pile", async () => {
    const utilisateur = horlogeFactice();
    await afficher(FILE);
    await carte(/Brumeval/);

    await utilisateur.click(screen.getByRole("button", { name: "Pas intéressé" }));
    await utilisateur.click(await screen.findByRole("button", { name: "Annuler" }));
    expect(await carte(/Brumeval/)).toBeInTheDocument();

    await utilisateur.click(screen.getByRole("button", { name: "Pas intéressé" }));
    expect(await carte(/Cobaltix/)).toBeInTheDocument();
    expect(screen.getByText("Offre 1 sur 1")).toBeInTheDocument();
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(ecrits().map((a) => a.chemin)).toEqual(["/api/offres/3/ecarter"]);

    await utilisateur.click(screen.getByRole("link", { name: "Retour à la pile" }));
    await carte(/Pixelia/);
    expect(screen.getByText("1/3")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "À lire : 1" })).toBeInTheDocument();
  });
});
