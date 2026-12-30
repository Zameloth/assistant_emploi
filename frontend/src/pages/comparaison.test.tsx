import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Etat = components["schemas"]["Comparaisons"];
type Anonyme = components["schemas"]["ComparaisonAnonyme"];

const faux = vi.hoisted(() => ({
  pile: [] as Anonyme[],
  rapports: [] as Etat["rapports"],
  illisibles: [] as string[],
  total: 0,
  choix: [] as { chemin: string; corps: unknown }[],
  refus: null as null | { statut: number; detail: string },
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    if (requete.method === "POST") {
      faux.choix.push({ chemin, corps: await requete.json() });
      if (faux.refus) {
        return Response.json({ detail: faux.refus.detail }, { status: faux.refus.statut });
      }
      faux.pile = faux.pile.slice(1);
      return Response.json({
        a: { role: "nouvelle", prompt: "v4", modele: "modele-x", effort: "low" },
        b: { role: "ancienne", prompt: "v3", modele: "modele-x", effort: "low" },
      });
    }
    if (chemin === "/api/labels/comparaisons") {
      return Response.json({
        courante: faux.pile[0] ?? null,
        faites: faux.pile.length ? faux.total - faux.pile.length : 0,
        total: faux.pile.length ? faux.total : 0,
        rapports: faux.rapports,
        illisibles: faux.illisibles,
      });
    }
    return Response.json({ detail: "hors sujet" }, { status: 500 });
  };
  return { api: creerClient(fetchFaux) };
});

const comparaison = (id: number, entreprise: string): Anonyme => ({
  id,
  entreprise,
  intitule: "Ingénieur ML",
  lieu: "Paris",
  texte: `Offre de ${entreprise}.`,
  a: { motivation: `Motivation A ${entreprise}`, accroche: "Accroche A" },
  b: { motivation: `Motivation B ${entreprise}`, accroche: "Accroche B" },
});

async function ouvrir(largeur?: number) {
  await afficher("/labels", largeur);
  await userEvent.click(await screen.findByRole("button", { name: "Comparaison" }));
}

beforeEach(() => {
  faux.pile = [comparaison(1, "Pixelia"), comparaison(2, "Cobaltix")];
  faux.total = 2;
  faux.rapports = [];
  faux.illisibles = [];
  faux.choix = [];
  faux.refus = null;
});

describe("mode Comparaison", () => {
  it("montre l'Offre puis A et B, sans rien des versions", async () => {
    await ouvrir();

    expect(await screen.findByText("Pixelia · Ingénieur ML")).toBeInTheDocument();
    const a = screen.getByRole("region", { name: "A" });
    expect(within(a).getByText("Motivation A Pixelia")).toBeInTheDocument();
    expect(within(a).getByText("Accroche A")).toBeInTheDocument();
    const b = screen.getByRole("region", { name: "B" });
    expect(within(b).getByText("Motivation B Pixelia")).toBeInTheDocument();
    expect(screen.queryByText(/v3|v4|ancienne|nouvelle/i)).not.toBeInTheDocument();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "0 sur 2");
  });

  it("dévoile les versions après le choix, puis passe à la suivante", async () => {
    await ouvrir();

    await userEvent.click(await screen.findByRole("button", { name: "Égalité" }));

    const a = screen.getByRole("region", { name: "A" });
    expect(await within(a).findByText(/Nouvelle version · v4/)).toBeInTheDocument();
    expect(within(a).getByText("Motivation A Pixelia")).toBeInTheDocument();
    expect(faux.choix).toEqual([
      { chemin: "/api/labels/comparaisons/1", corps: { choix: "egalite" } },
    ]);
    expect(screen.queryByRole("button", { name: "Égalité" })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Continuer" }));

    expect(await screen.findByText("Cobaltix · Ingénieur ML")).toBeInTheDocument();
    expect(screen.queryByText(/v3|v4/)).not.toBeInTheDocument();
  });

  it("se fait au clavier : A, B ou E, une seule fois par paire", async () => {
    await ouvrir(1280);
    await screen.findByText("Pixelia · Ingénieur ML");

    await userEvent.keyboard("b");
    await screen.findByText(/Nouvelle version/);
    await userEvent.keyboard("a");

    expect(faux.choix.map((c) => c.corps)).toEqual([{ choix: "b" }]);
  });

  it("garde la paire à juger si le choix est refusé", async () => {
    faux.refus = { statut: 503, detail: "Dépôt bloqué" };
    await ouvrir();

    await userEvent.click(await screen.findByRole("button", { name: "Je préfère A" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Dépôt bloqué");
    expect(screen.getByRole("button", { name: "Je préfère A" })).toBeEnabled();
    expect(screen.queryByText(/v4/)).not.toBeInTheDocument();
  });

  it("donne le rapport d'une série terminée et sa décision", async () => {
    faux.pile = [];
    const version = { modele: "modele-x", effort: "low" };
    faux.rapports = [
      {
        serie: "s2",
        ancienne: { prompt: "v3", ...version },
        nouvelle: { prompt: "v4", ...version },
        gagnees: 4,
        nulles: 1,
        perdues: 5,
        manquantes: 0,
        remplace: true,
      },
    ];
    await ouvrir();

    expect(await screen.findByText("Aucune Comparaison à juger.")).toBeInTheDocument();
    const rapport = screen.getByRole("article", { name: /s2/ });
    expect(rapport).toHaveTextContent("4 gagnées · 1 égalité · 5 perdues");
    expect(rapport).toHaveTextContent("50 % gagnées ou à égalité");
    expect(rapport).toHaveTextContent("La nouvelle version remplace l'ancienne");
    await waitFor(() => expect(screen.queryByRole("progressbar")).not.toBeInTheDocument());
  });

  it("ne tranche pas quand des Comparaisons manquent", async () => {
    faux.pile = [];
    const version = { modele: "modele-x", effort: "low" };
    faux.rapports = [
      {
        serie: "s3",
        ancienne: { prompt: "v3", ...version },
        nouvelle: { prompt: "v4", ...version },
        gagnees: 1,
        nulles: 0,
        perdues: 1,
        manquantes: 8,
        remplace: null,
      },
    ];
    await ouvrir();

    const rapport = await screen.findByRole("article", { name: /s3/ });
    expect(rapport).toHaveTextContent("8 manquantes");
    expect(rapport).toHaveTextContent("Pas de décision");
    expect(rapport).not.toHaveTextContent(/remplace|reste en place/);
  });
});
