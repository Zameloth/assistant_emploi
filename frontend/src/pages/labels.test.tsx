import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Offre = components["schemas"]["OffreSansAvis"];
type Stratification = components["schemas"]["StratificationAffichee"];
type OffreAPieges = components["schemas"]["OffreAPieges"];

const PC = 1280;

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  pile: [] as Offre[],
  coherence: [] as Offre[],
  pieges: [] as OffreAPieges[],
  illisibles: [] as string[],
  accord: { total: 0, identiques: 0, taux: null as number | null },
  stratification: {
    go: 6,
    no_go: 5,
    eliminees: 5,
    no_go_total: 10,
    avec_pieges: 4,
    pieges_manquants: ["senior_sans_chiffre"],
    cible_go: 15,
    cible_no_go: 15,
    cible_eliminees: 10,
    atteinte: false,
  } as Stratification,
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
  refuser: null as null | { statut: number; detail: string },
  injoignable: false,
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    const corps = requete.method !== "GET" ? await requete.json().catch(() => null) : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    if (requete.method === "PUT") {
      if (faux.injoignable) throw new TypeError("Failed to fetch");
      if (faux.refuser) {
        return Response.json({ detail: faux.refuser.detail }, { status: faux.refuser.statut });
      }
      const id = chemin.split("/").at(-1);
      const { pieges } = corps as { pieges: OffreAPieges["pieges"] };
      faux.pieges = faux.pieges.map((o) => (o.id === id ? { ...o, pieges } : o));
      faux.stratification = {
        ...faux.stratification,
        avec_pieges: faux.pieges.filter((o) => o.pieges.length > 0).length,
      };
      return new Response(null, { status: 204 });
    }
    if (requete.method === "POST") {
      if (faux.refuser) {
        return Response.json({ detail: faux.refuser.detail }, { status: faux.refuser.statut });
      }
      if (/^\/api\/labels\/\d+$/.test(chemin)) {
        const id = Number(chemin.split("/").at(-1));
        faux.pile = faux.pile.filter((o) => o.id !== id);
      }
      if (chemin.startsWith("/api/labels/coherence/")) {
        const id = Number(chemin.split("/").at(-1));
        faux.coherence = faux.coherence.filter((o) => o.id !== id);
        faux.accord = {
          total: faux.accord.total + 1,
          identiques: faux.accord.identiques + 1,
          taux: 1,
        };
      }
      return new Response(null, { status: 204 });
    }
    if (chemin === "/api/labels/pieges") {
      return Response.json({ offres: faux.pieges });
    }
    if (chemin === "/api/labels/coherence") {
      return Response.json({ offres: faux.coherence, accord: faux.accord });
    }
    return Response.json({
      pile: faux.pile,
      stratification: faux.stratification,
      illisibles: faux.illisibles,
    });
  };
  return { api: creerClient(fetchFaux) };
});

function offre(id: number, entreprise: string): Offre {
  return {
    id,
    entreprise,
    titre: "Ingénieur data",
    ville: "Paris",
    url: `https://example.com/${entreprise.toLowerCase()}/1`,
    texte: `Offre de ${entreprise} : Python, SQL.`,
    texte_partiel: false,
    a_l_aveugle: false,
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
  faux.coherence = [];
  faux.pieges = [];
  faux.stratification = { ...faux.stratification, avec_pieges: 4 };
  faux.illisibles = [];
  faux.accord = { total: 0, identiques: 0, taux: null };
  faux.appels = [];
  faux.refuser = null;
  faux.injoignable = false;
});

describe("labellisation à l'aveugle", () => {
  it("présente l'Offre et son texte, sans score ni Verdict", async () => {
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/labels");

    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    expect(within(carte).getByText(/Offre de Pixelia : Python, SQL\./)).toBeInTheDocument();
    expect(screen.queryByLabelText("Score")).not.toBeInTheDocument();
    expect(screen.queryByText(/postuler|passer|verdict|score|alerte/i)).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "0 sur 2");
  });

  it("« Go » écrit le Label après les 5 s du toast et passe à l'Offre suivante", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Go" }));

    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Go · Pixelia/);
    await act(() => vi.advanceTimersByTimeAsync(4900));
    expect(ecrits()).toEqual([]);
    await act(() => vi.advanceTimersByTimeAsync(200));
    await waitFor(() =>
      expect(ecrits()).toEqual([
        { methode: "POST", chemin: "/api/labels/1", corps: { valeur: "go" } },
      ]),
    );
  });

  it("« No-go » accepte un motif ajouté depuis le toast : un Critère éliminatoire et une note", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "No-go" }));
    await user.click(screen.getByRole("button", { name: "Ajouter un motif" }));
    await user.click(screen.getByText("Lieu", { exact: true }));
    await user.type(screen.getByLabelText(/Précision/), "Trop loin");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "No-go" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        {
          methode: "POST",
          chemin: "/api/labels/1",
          corps: { valeur: "no_go", motif: "lieu", note: "Trop loin" },
        },
      ]),
    );
  });

  it("« Annuler » remet l'Offre en tête sans rien écrire", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await user.click(screen.getByRole("button", { name: "Annuler" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
    expect(ecrits()).toEqual([]);
  });

  it("les raccourcis G et N labellisent sur PC, J et K naviguent", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix"), offre(3, "Ondalis")];
    await afficher("/labels", PC);
    await screen.findByRole("article", { name: /Pixelia/ });

    await user.keyboard("j");
    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    await user.keyboard("g");
    expect(await screen.findByRole("article", { name: /Ondalis/ })).toBeInTheDocument();
    await user.keyboard("n");
    await act(() => vi.advanceTimersByTimeAsync(6000));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        { methode: "POST", chemin: "/api/labels/2", corps: { valeur: "go" } },
        { methode: "POST", chemin: "/api/labels/3", corps: { valeur: "no_go" } },
      ]),
    );
    expect(screen.getByRole("button", { name: "Go" })).toHaveAttribute("aria-keyshortcuts", "G");
    expect(screen.getByRole("button", { name: "No-go" })).toHaveAttribute("aria-keyshortcuts", "N");
  });

  it("une écriture refusée remet l'Offre en tête avec l'erreur", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    faux.refuser = { statut: 503, detail: "Dépôt bloqué" };
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(await screen.findByRole("alert")).toHaveTextContent("Pixelia : Dépôt bloqué");
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
  });

  it("une pile vide le dit", async () => {
    await afficher("/labels");

    expect(await screen.findByText("Aucune Offre à labelliser.")).toBeInTheDocument();
  });
});

describe("Offre à l'aveugle sans aucun texte", () => {
  const sansTexte = (id: number, entreprise: string): Offre => ({
    ...offre(id, entreprise),
    texte: null,
    a_l_aveugle: true,
  });
  const indisponible = () => screen.findByRole("button", { name: "Texte indisponible" });

  it("demande sa lecture, sans go ni no-go : ni bouton, ni swipe, ni touche", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte(1, "Pixelia")];
    const { unmount } = await afficher("/labels");
    expect((await screen.findByRole("article")).className).not.toMatch(/cursor-grab/);
    unmount();

    await afficher("/labels", PC);
    await indisponible();
    expect(screen.getByRole("link", { name: "Ouvrir l'Offre" })).toHaveAttribute(
      "href",
      "https://example.com/pixelia/1",
    );
    expect(screen.getByText(/La lecture se fait sur PC/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Go" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "No-go" })).not.toBeInTheDocument();
    await user.keyboard("gn");
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(ecrits()).toEqual([]);
    expect(screen.getByRole("article", { name: /Pixelia/ })).toBeInTheDocument();
  });

  it("sans URL, seul « Texte indisponible » est proposé", async () => {
    faux.pile = [{ ...sansTexte(1, "Pixelia"), url: null }];
    await afficher("/labels");

    expect(await indisponible()).toBeEnabled();
    expect(screen.queryByRole("link", { name: "Ouvrir l'Offre" })).not.toBeInTheDocument();
    expect(screen.queryByText(/La lecture se fait sur PC/)).not.toBeInTheDocument();
  });

  it("avec un extrait seulement, se complète en l'ouvrant ou se labellise", async () => {
    faux.pile = [
      { ...offre(1, "Pixelia"), texte: "Un extrait…", texte_partiel: true, a_l_aveugle: true },
    ];
    await afficher("/labels");

    expect(await screen.findByText(/n'est qu'un extrait/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ouvrir l'Offre" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
  });

  it("avec un extrait seulement, sort aussi par « Texte indisponible »", async () => {
    const user = horlogeFactice();
    faux.pile = [
      { ...sansTexte(1, "Pixelia"), texte: "Un extrait…", texte_partiel: true },
      { ...sansTexte(2, "Cobaltix"), texte: "Le poste, en entier." },
    ];
    await afficher("/labels");

    await user.click(await indisponible());
    await act(() => vi.advanceTimersByTimeAsync(5100));

    await waitFor(() =>
      expect(ecrits().map((a) => a.chemin)).toEqual(["/api/labels/1/texte-indisponible"]),
    );
    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Texte indisponible" })).not.toBeInTheDocument();
  });

  it("une Offre d'une Candidature passée, sans texte, se labellise comme avant", async () => {
    faux.pile = [{ ...offre(1, "Pixelia"), texte: null }];
    await afficher("/labels");

    expect(await screen.findByRole("button", { name: "Go" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Texte indisponible" })).not.toBeInTheDocument();
  });

  it("« Texte indisponible » s'annule ; sinon il s'écrit après le toast", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte(1, "Pixelia"), offre(2, "Cobaltix")];
    await afficher("/labels");

    await user.click(await indisponible());
    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(/Texte indisponible · Pixelia/);
    await user.click(screen.getByRole("button", { name: "Annuler" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(ecrits()).toEqual([]);

    await user.click(await indisponible());
    await act(() => vi.advanceTimersByTimeAsync(5100));
    await waitFor(() =>
      expect(ecrits().map((a) => a.chemin)).toEqual(["/api/labels/1/texte-indisponible"]),
    );
    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
  });

  it("un refus s'affiche et l'Offre revient, avec le texte posé entre-temps", async () => {
    const user = horlogeFactice();
    faux.pile = [sansTexte(1, "Pixelia"), offre(2, "Cobaltix")];
    faux.refuser = { statut: 409, detail: "Cette Offre a son texte complet : go ou no-go" };
    await afficher("/labels");

    await user.click(await indisponible());
    faux.pile = [{ ...sansTexte(1, "Pixelia"), texte: "Posé entre-temps." }, offre(2, "Cobaltix")];
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Pixelia : Cette Offre a son texte complet",
    );
    expect(await screen.findByText("Posé entre-temps.")).toBeInTheDocument();
  });
});

describe("Offre sortie du golden set depuis une autre page", () => {
  it("quitte la pile après le refus", async () => {
    const user = horlogeFactice();
    faux.pile = [{ ...offre(1, "Pixelia"), texte: null, a_l_aveugle: true }, offre(2, "Cobaltix")];
    faux.refuser = { statut: 409, detail: "Cette Offre est déjà sortie du golden set" };
    await afficher("/labels", PC);

    await user.click(await screen.findByRole("button", { name: "Texte indisponible" }));
    faux.pile = [offre(2, "Cobaltix")];
    await act(() => vi.advanceTimersByTimeAsync(5100));

    expect(await screen.findByRole("alert")).toHaveTextContent("déjà sortie");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Pixelia/ })).not.toBeInTheDocument(),
    );
    expect(await screen.findByRole("article", { name: /Cobaltix/ })).toBeInTheDocument();
  });
});

describe("rapport de stratification", () => {
  it("compte go, no-go, éliminées et pièges face aux cibles", async () => {
    await afficher("/labels");

    const rapport = await screen.findByRole("region", { name: "Stratification" });

    expect(within(rapport).getByText("Go 6 / 15")).toBeInTheDocument();
    expect(within(rapport).getByText("No-go 5 / 15")).toBeInTheDocument();
    expect(within(rapport).getByText("Éliminées 5 / 10")).toBeInTheDocument();
    expect(within(rapport).getByText("Total des no-go (information) : 10")).toBeInTheDocument();
    expect(within(rapport).getByText(/Pièges : 4 Offres/)).toBeInTheDocument();
    expect(
      within(rapport).getByText(/Pièges manquants : Séniorité sans chiffre/),
    ).toBeInTheDocument();
  });
});

describe("mode cohérence", () => {
  it("re-présente les Offres sans leur Label et écrit un Label de cohérence", async () => {
    const user = userEvent.setup();
    faux.coherence = [offre(7, "Brumeval")];
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Cohérence" }));
    const carte = await screen.findByRole("article", { name: /Brumeval/ });
    expect(within(carte).getByText(/Offre de Brumeval/)).toBeInTheDocument();
    expect(screen.queryByText(/postuler|passer|verdict|score/i)).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Go" }));

    await waitFor(() =>
      expect(ecrits()).toEqual([
        { methode: "POST", chemin: "/api/labels/coherence/7", corps: { valeur: "go" } },
      ]),
    );
    expect(await screen.findByText(/Accord avec toi-même : 1 sur 1 \(100 %\)/)).toBeInTheDocument();
  });

  it("G et N labellisent aussi en mode cohérence sur PC", async () => {
    const user = userEvent.setup();
    faux.coherence = [offre(7, "Brumeval")];
    await afficher("/labels", PC);

    await user.click(await screen.findByRole("button", { name: "Cohérence" }));
    await screen.findByRole("article", { name: /Brumeval/ });
    await user.keyboard("n");

    await waitFor(() =>
      expect(ecrits()).toEqual([
        { methode: "POST", chemin: "/api/labels/coherence/7", corps: { valeur: "no_go" } },
      ]),
    );
  });

  it("sans Offre assez ancienne, il l'explique", async () => {
    const user = userEvent.setup();
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Cohérence" }));

    expect(await screen.findByText(/Aucune Offre à re-labelliser/)).toBeInTheDocument();
  });
});

describe("séance de labellisation", () => {
  it("ne réaffiche pas les Offres labellisées après un détour par le mode Cohérence", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix"), offre(3, "Ondalis")];
    await afficher("/labels");
    await screen.findByRole("article", { name: /Pixelia/ });

    for (const nom of ["Go", "No-go", "Go"]) {
      await user.click(screen.getByRole("button", { name: nom }));
      await act(() => vi.advanceTimersByTimeAsync(6000));
    }
    await waitFor(() => expect(ecrits()).toHaveLength(3));
    await user.click(screen.getByRole("button", { name: "Cohérence" }));
    await user.click(screen.getByRole("button", { name: "Labellisation" }));

    expect(await screen.findByText("Aucune Offre à labelliser.")).toBeInTheDocument();
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
  });

  it("ne lit la pile qu'une fois au chargement", async () => {
    faux.pile = [offre(1, "Pixelia")];
    await afficher("/labels");
    await screen.findByRole("article", { name: /Pixelia/ });

    const lectures = faux.appels.filter((a) => a.methode === "GET" && a.chemin === "/api/labels");
    expect(lectures).toHaveLength(1);
  });

  it("signale les fichiers du golden set illisibles", async () => {
    faux.illisibles = ["99_cassee"];
    await afficher("/labels");

    expect(await screen.findByText(/99_cassee/)).toBeInTheDocument();
  });

  it("un Label déjà donné (409) remet l'Offre en tête avec le message du serveur", async () => {
    const user = horlogeFactice();
    faux.pile = [offre(1, "Pixelia"), offre(2, "Cobaltix")];
    faux.refuser = { statut: 409, detail: "Cette Offre a déjà son Label" };
    await afficher("/labels");

    await user.click(await screen.findByRole("button", { name: "Go" }));
    await act(() => vi.advanceTimersByTimeAsync(6000));

    expect(await screen.findByRole("alert")).toHaveTextContent("Cette Offre a déjà son Label");
  });
});

function offreAPieges(id: string, entreprise: string, extra: Partial<OffreAPieges> = {}) {
  return {
    id,
    entreprise,
    intitule: "Data Scientist",
    lieu: "Paris 9e",
    texte: `Offre de ${entreprise} : Python, SQL.`,
    pieges: [],
    indices: [],
    ...extra,
  } satisfies OffreAPieges;
}

const marquages = () => faux.appels.filter((a) => a.methode === "PUT");

describe("pièges du golden set", () => {
  async function ouvrirLesPieges() {
    const user = userEvent.setup();
    await afficher("/labels");
    await user.click(await screen.findByRole("button", { name: "Pièges" }));
    return user;
  }

  it("présente les candidates avec l'extrait qui les signale, sans Label ni avis", async () => {
    faux.pieges = [
      offreAPieges("03_vectorielle", "Vectorielle", {
        indices: [{ piege: "fourchette_experience", extrait: "3 à 5 ans" }],
      }),
    ];
    await ouvrirLesPieges();

    const carte = await screen.findByRole("article", { name: /Vectorielle/ });

    expect(within(carte).getByText(/« 3 à 5 ans »/)).toBeInTheDocument();
    expect(
      within(carte).getByRole("checkbox", { name: "Fourchette d'expérience" }),
    ).not.toBeChecked();
    expect(within(carte).queryByText(/\bgo\b|no-go|score|verdict|adéquation/i)).toBeNull();
  });

  it("cocher un piège l'écrit et met à jour le rapport de stratification", async () => {
    faux.pieges = [
      offreAPieges("03_vectorielle", "Vectorielle", {
        indices: [{ piege: "fourchette_experience", extrait: "3 à 5 ans" }],
      }),
    ];
    faux.stratification = { ...faux.stratification, avec_pieges: 0 };
    const user = await ouvrirLesPieges();
    const carte = await screen.findByRole("article", { name: /Vectorielle/ });

    await user.click(within(carte).getByRole("checkbox", { name: "Fourchette d'expérience" }));

    await waitFor(() =>
      expect(marquages()).toEqual([
        {
          methode: "PUT",
          chemin: "/api/labels/pieges/03_vectorielle",
          corps: { pieges: ["fourchette_experience"] },
        },
      ]),
    );
    const rapport = screen.getByRole("region", { name: "Stratification" });
    expect(await within(rapport).findByText(/Pièges : 1 Offre\b/)).toBeInTheDocument();
    expect(within(carte).getByRole("checkbox", { name: "Fourchette d'expérience" })).toBeChecked();
  });

  it("décocher un piège le retire sans toucher aux autres", async () => {
    faux.pieges = [
      offreAPieges("05_orbis", "Orbis Conseil", {
        pieges: ["esn_client_final", "senior_sans_chiffre"],
      }),
    ];
    const user = await ouvrirLesPieges();
    const carte = await screen.findByRole("article", { name: /Orbis Conseil/ });

    await user.click(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" }));

    await waitFor(() =>
      expect(marquages()).toEqual([
        {
          methode: "PUT",
          chemin: "/api/labels/pieges/05_orbis",
          corps: { pieges: ["esn_client_final"] },
        },
      ]),
    );
    await waitFor(() =>
      expect(
        within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" }),
      ).not.toBeChecked(),
    );
  });

  it("ne montre d'abord que les candidates et les Offres marquées, puis toutes sur demande", async () => {
    faux.pieges = [
      offreAPieges("01_lumen", "Lumen"),
      offreAPieges("08_pixelia", "Pixelia", { pieges: ["senior_sans_chiffre"] }),
      offreAPieges("04_marees", "Marées", {
        indices: [{ piege: "full_remote_hors_idf", extrait: "full remote · Bordeaux" }],
      }),
    ];
    const user = await ouvrirLesPieges();

    await screen.findByRole("article", { name: /Pixelia/ });
    expect(screen.getByRole("article", { name: /Marées/ })).toBeInTheDocument();
    expect(screen.queryByRole("article", { name: /Lumen/ })).toBeNull();

    await user.click(screen.getByRole("checkbox", { name: /Toutes les Offres labellisées/ }));

    expect(screen.getByRole("article", { name: /Lumen/ })).toBeInTheDocument();
  });

  it("un refus du Dépôt s'affiche et laisse la case comme avant", async () => {
    faux.pieges = [offreAPieges("08_pixelia", "Pixelia", { pieges: ["senior_sans_chiffre"] })];
    faux.refuser = { statut: 503, detail: "Dépôt bloqué" };
    const user = await ouvrirLesPieges();
    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    await user.click(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Pixelia : Dépôt bloqué");
    expect(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" })).toBeChecked();
  });

  it("un serveur injoignable s'affiche et rend la main", async () => {
    faux.pieges = [offreAPieges("08_pixelia", "Pixelia", { pieges: ["senior_sans_chiffre"] })];
    faux.injoignable = true;
    const user = await ouvrirLesPieges();
    const carte = await screen.findByRole("article", { name: /Pixelia/ });

    await user.click(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Pixelia : le serveur est injoignable",
    );
    expect(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" })).toBeEnabled();
    expect(within(carte).getByRole("checkbox", { name: "Séniorité sans chiffre" })).toBeChecked();
  });
});
