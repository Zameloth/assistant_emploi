import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { afficher } from "@/test-utils";

type Proposition = {
  id: number;
  dossier: string;
  type: string;
  statut: string;
  creee_le: string;
  entreprise: string | null;
  intitule: string | null;
  date_entretien: string | null;
  type_entretien: string | null;
};

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  propositions: [] as Proposition[],
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
  refuser: null as null | { statut: number; detail: string },
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    const corps = requete.method === "POST" ? await requete.json().catch(() => null) : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    const action = /^\/api\/propositions\/(\d+)\/(confirmer|ecarter)$/.exec(chemin);
    if (action) {
      if (faux.refuser) {
        return Response.json({ detail: faux.refuser.detail }, { status: faux.refuser.statut });
      }
      faux.propositions = faux.propositions.filter((p) => p.id !== Number(action[1]));
      return new Response(null, { status: 204 });
    }
    const une = /^\/api\/propositions\/(\d+)$/.exec(chemin);
    if (une) {
      const trouvee = faux.propositions.find((p) => p.id === Number(une[1]));
      return trouvee ? Response.json(trouvee) : Response.json({ detail: "inconnue" }, { status: 404 });
    }
    return Response.json(faux.propositions);
  };
  return { api: creerClient(fetchFaux) };
});

function proposition(id: number, type: string, entreprise = "Brumeval"): Proposition {
  return {
    id,
    dossier: `${entreprise}_2026-11-01`,
    type,
    statut: "en_attente",
    creee_le: "2026-12-03T09:00:00+01:00",
    entreprise,
    intitule: "Data Analyst",
    date_entretien: null,
    type_entretien: null,
  };
}

beforeEach(() => {
  faux.propositions = [];
  faux.appels = [];
  faux.refuser = null;
});

describe("onglet À confirmer", () => {
  it("liste les propositions avec leur Candidature, chacune menant à son détail", async () => {
    faux.propositions = [proposition(1, "relance"), proposition(2, "sans_reponse", "Cobaltix")];
    await afficher("/a-confirmer");

    const lien = await screen.findByRole("link", { name: /Cobaltix/ });

    expect(lien).toHaveAttribute("href", "/a-confirmer/2");
    expect(screen.getByText(/Relance/)).toBeInTheDocument();
    expect(screen.getByText(/Passer à « sans réponse »/)).toBeInTheDocument();
  });

  it("dit qu'il n'y a rien à confirmer quand la liste est vide", async () => {
    await afficher("/a-confirmer");

    expect(await screen.findByText("Rien à confirmer.")).toBeInTheDocument();
  });

  it("confirmer une proposition l'envoie à l'API et la retire de la liste", async () => {
    faux.propositions = [proposition(1, "sans_reponse")];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    expect(faux.appels).toContainEqual({
      methode: "POST",
      chemin: "/api/propositions/1/confirmer",
      corps: {},
    });
  });

  it("écarter une proposition l'envoie à l'API et la retire de la liste", async () => {
    faux.propositions = [proposition(1, "relance")];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Écarter" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    expect(faux.appels.map((a) => a.chemin)).toContain("/api/propositions/1/ecarter");
  });

  it("un Entretien se confirme depuis son détail, où l'on saisit sa date et son type", async () => {
    faux.propositions = [proposition(3, "entretien")];
    await afficher("/a-confirmer");

    const lien = await screen.findByRole("link", { name: /Brumeval/ });
    expect(screen.queryByRole("button", { name: "Confirmer" })).not.toBeInTheDocument();
    await userEvent.click(lien);
    await userEvent.type(await screen.findByLabelText("Date et heure"), "2026-12-10T14:30");
    await userEvent.selectOptions(screen.getByLabelText("Type d'Entretien"), "technique");
    await userEvent.click(screen.getByRole("button", { name: "Confirmer" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    const envoi = faux.appels.find((a) => a.chemin === "/api/propositions/3/confirmer");
    expect(envoi?.corps).toMatchObject({ type_entretien: "technique" });
    expect((envoi?.corps as { date_entretien: string }).date_entretien).toMatch(
      /^2026-12-10T14:30:00/,
    );
  });

  it("le bouton Confirmer d'un Entretien reste inactif tant que la date manque", async () => {
    faux.propositions = [proposition(3, "entretien")];
    await afficher("/a-confirmer/3");

    expect(await screen.findByRole("button", { name: "Confirmer" })).toBeDisabled();
  });

  it("affiche le refus de l'API quand la Candidature a changé entre-temps", async () => {
    faux.propositions = [proposition(1, "sans_reponse")];
    faux.refuser = { statut: 409, detail: "une Candidature « refusee » ne peut pas passer" };
    await afficher("/a-confirmer/1");

    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("ne peut pas passer");
  });
});

describe("saisie de la date d'un Entretien", () => {
  it.each([
    ["2026-12-10T14:30", "2026-12-10T14:30:00+01:00"],
    ["2026-07-10T14:30", "2026-07-10T14:30:00+02:00"],
  ])("%s se lit à l'heure de Paris (%s)", async (saisie, attendu) => {
    const { avecDecalageDeParis } = await import("@/pages/a-confirmer");

    expect(avecDecalageDeParis(saisie)).toBe(attendu);
  });
});
