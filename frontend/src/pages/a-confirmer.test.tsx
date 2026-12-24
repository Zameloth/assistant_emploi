import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

type Suggestion = components["schemas"]["SuggestionAffichee"];

// Un « backend » en mémoire : le fetch du client d'API y est branché.
const faux = vi.hoisted(() => ({
  suggestions: [] as Suggestion[],
  appels: [] as { methode: string; chemin: string; corps: unknown }[],
  refuser: null as null | { statut: number; detail: string },
  sansSuite: [] as {
    id: number;
    objet: string;
    expediteur: string;
    recu_le: string;
    dossier: string | null;
    entreprise: string | null;
  }[],
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = new URL(requete.url).pathname;
    const corps = requete.method === "POST" ? await requete.json().catch(() => null) : null;
    faux.appels.push({ methode: requete.method, chemin, corps });
    if (chemin === "/api/messages/sans-suite") return Response.json(faux.sansSuite);
    const action = /^\/api\/suggestions\/(\d+)\/(confirmer|ecarter)$/.exec(chemin);
    if (action) {
      if (faux.refuser) {
        return Response.json({ detail: faux.refuser.detail }, { status: faux.refuser.statut });
      }
      faux.suggestions = faux.suggestions.filter((p) => p.id !== Number(action[1]));
      return new Response(null, { status: 204 });
    }
    const une = /^\/api\/suggestions\/(\d+)$/.exec(chemin);
    if (une) {
      const trouvee = faux.suggestions.find((p) => p.id === Number(une[1]));
      return trouvee
        ? Response.json(trouvee)
        : Response.json({ detail: "inconnue" }, { status: 404 });
    }
    return Response.json(faux.suggestions);
  };
  return { api: creerClient(fetchFaux) };
});

function suggestion(
  id: number,
  type: Suggestion["type"],
  entreprise = "Brumeval",
  reste: Partial<Suggestion> = {},
): Suggestion {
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
    message: null,
    saisie_entretien: type === "entretien" || type === "reouverture",
    ...reste,
  };
}

beforeEach(() => {
  faux.suggestions = [];
  faux.appels = [];
  faux.refuser = null;
  faux.sansSuite = [];
});

describe("onglet À confirmer", () => {
  it("liste les suggestions avec leur Candidature, chacune menant à son détail", async () => {
    faux.suggestions = [suggestion(1, "relance"), suggestion(2, "sans_reponse", "Cobaltix")];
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

  it("confirmer une suggestion l'envoie à l'API et la retire de la liste", async () => {
    faux.suggestions = [suggestion(1, "sans_reponse")];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    expect(faux.appels).toContainEqual({
      methode: "POST",
      chemin: "/api/suggestions/1/confirmer",
      corps: {},
    });
  });

  it("pour une Relance, Confirmer devient « Je l'ai relancé moi-même »", async () => {
    faux.suggestions = [suggestion(1, "relance")];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Je l'ai relancé moi-même" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    expect(faux.appels.map((a) => a.chemin)).toContain("/api/suggestions/1/confirmer");
    expect(screen.queryByRole("button", { name: "Confirmer" })).not.toBeInTheDocument();
  });

  it("écarter une suggestion l'envoie à l'API et la retire de la liste", async () => {
    faux.suggestions = [suggestion(1, "relance")];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Écarter" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    expect(faux.appels.map((a) => a.chemin)).toContain("/api/suggestions/1/ecarter");
  });

  it("un Entretien se confirme depuis son détail, où l'on saisit sa date et son type", async () => {
    faux.suggestions = [suggestion(3, "entretien")];
    await afficher("/a-confirmer");

    const lien = await screen.findByRole("link", { name: /Brumeval/ });
    expect(screen.queryByRole("button", { name: "Confirmer" })).not.toBeInTheDocument();
    await userEvent.click(lien);
    await userEvent.type(await screen.findByLabelText("Date et heure"), "2026-12-10T14:30");
    await userEvent.selectOptions(screen.getByLabelText("Type d'Entretien"), "technique");
    await userEvent.click(screen.getByRole("button", { name: "Confirmer" }));

    await waitFor(() => expect(screen.getByText("Rien à confirmer.")).toBeInTheDocument());
    const envoi = faux.appels.find((a) => a.chemin === "/api/suggestions/3/confirmer");
    expect(envoi?.corps).toMatchObject({ type_entretien: "technique" });
    expect((envoi?.corps as { date_entretien: string }).date_entretien).toMatch(
      /^2026-12-10T14:30:00/,
    );
  });

  it("le bouton Confirmer d'un Entretien reste inactif tant que la date manque", async () => {
    faux.suggestions = [suggestion(3, "entretien")];
    await afficher("/a-confirmer/3");

    expect(await screen.findByRole("button", { name: "Confirmer" })).toBeDisabled();
  });

  it("affiche le refus de l'API quand la Candidature a changé entre-temps", async () => {
    faux.suggestions = [suggestion(1, "sans_reponse")];
    faux.refuser = { statut: 409, detail: "une Candidature « refusee » ne peut pas passer" };
    await afficher("/a-confirmer/1");

    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("ne peut pas passer");
  });
});

const EMAIL = {
  objet: "Suite à votre candidature - Data Analyst",
  expediteur: "robin@brumeval.example.org",
  recu_le: "2026-12-08T09:00:00Z",
};

describe("suggestions venues d'un email", () => {
  it.each([
    ["refus", "Refus reçu"],
    ["reponse", "Réponse reçue"],
    ["accuse_reception", "Accusé de réception"],
    ["profil_transmis", "Profil transmis"],
    ["relance_detectee", "Relance envoyée"],
    ["envoi_detecte", "Envoi par email"],
  ] as const)("une suggestion %s s'affiche comme « %s »", async (type, libelle) => {
    faux.suggestions = [suggestion(1, type)];
    await afficher("/a-confirmer");

    expect(await screen.findByText(libelle)).toBeInTheDocument();
  });

  it("montre l'objet, l'expéditeur et la date de l'email", async () => {
    faux.suggestions = [suggestion(1, "refus", "Brumeval", { message: EMAIL })];
    await afficher("/a-confirmer");

    const lien = await screen.findByRole("link", { name: /Brumeval/ });

    expect(lien).toHaveTextContent("Suite à votre candidature - Data Analyst");
    expect(lien).toHaveTextContent("robin@brumeval.example.org");
    expect(lien).toHaveTextContent("8 déc. 2026");
  });

  it("une suggestion d'email se confirme comme les autres", async () => {
    faux.suggestions = [suggestion(1, "refus", "Brumeval", { message: EMAIL })];
    await afficher("/a-confirmer");

    await userEvent.click(await screen.findByRole("button", { name: "Confirmer" }));

    expect(faux.appels).toContainEqual({
      methode: "POST",
      chemin: "/api/suggestions/1/confirmer",
      corps: {},
    });
  });

  it("la réouverture se confirme depuis son détail, avec la date et le type proposés", async () => {
    faux.suggestions = [
      suggestion(4, "reouverture", "Dunelec", {
        message: EMAIL,
        date_entretien: "2026-12-14T10:00:00Z",
        type_entretien: "rh",
      }),
    ];
    await afficher("/a-confirmer");

    await screen.findByRole("link", { name: /Dunelec/ });
    expect(screen.queryByRole("button", { name: "Confirmer" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: /Dunelec/ }));

    expect(await screen.findByLabelText("Date et heure")).toHaveValue("2026-12-14T11:00");
    expect(screen.getByLabelText("Type d'Entretien")).toHaveValue("rh");
  });
});

describe("emails sans suite", () => {
  it("les liste à part, sans bouton de confirmation", async () => {
    faux.sansSuite = [
      {
        id: 7,
        objet: "Les offres de la semaine",
        expediteur: "info@actu-emploi.example.com",
        recu_le: EMAIL.recu_le,
        dossier: null,
        entreprise: null,
      },
    ];
    await afficher("/a-confirmer");

    const section = await screen.findByRole("region", { name: "Emails sans suite" });

    expect(section).toHaveTextContent("Les offres de la semaine");
    expect(section).toHaveTextContent("info@actu-emploi.example.com");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("montre la Candidature à laquelle un email sans suite est rattaché", async () => {
    faux.sansSuite = [
      {
        id: 8,
        objet: "Bonne nouvelle",
        expediteur: "marie@ardoise.example.org",
        recu_le: EMAIL.recu_le,
        dossier: "Ardoise_2026-10-01",
        entreprise: "Ardoise",
      },
    ];
    await afficher("/a-confirmer");

    const section = await screen.findByRole("region", { name: "Emails sans suite" });

    expect(section).toHaveTextContent("Ardoise");
  });

  it("n'affiche pas la section quand il n'y en a aucun", async () => {
    await afficher("/a-confirmer");

    await screen.findByText("Rien à confirmer.");
    expect(screen.queryByRole("region", { name: "Emails sans suite" })).not.toBeInTheDocument();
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

describe("date pré-remplie d'un Entretien", () => {
  it.each([
    ["en hiver", "2026-12-10T13:30:00Z", "2026-12-10T14:30"],
    ["en été", "2026-07-10T12:30:00Z", "2026-07-10T14:30"],
    ["avec un décalage de Paris", "2026-07-10T14:30:00+02:00", "2026-07-10T14:30"],
  ])("%s, l'heure reçue s'affiche à l'heure de Paris", async (_quand, recue, attendue) => {
    faux.suggestions = [
      suggestion(3, "entretien", "Brumeval", { date_entretien: recue, type_entretien: "rh" }),
    ];
    await afficher("/a-confirmer/3");

    expect(await screen.findByLabelText("Date et heure")).toHaveValue(attendue);
    expect(screen.getByLabelText("Type d'Entretien")).toHaveValue("rh");
  });
});

describe("suggestion déjà traitée", () => {
  it.each([
    ["confirmee", "Confirmée"],
    ["ecartee", "Écartée"],
    ["caduque", "Caduque"],
  ] as const)(
    "le détail d'une suggestion %s affiche son statut, sans boutons",
    async (statut, texte) => {
      faux.suggestions = [suggestion(5, "sans_reponse", "Brumeval", { statut })];
      await afficher("/a-confirmer/5");

      expect(await screen.findByText(texte)).toBeInTheDocument();
      expect(screen.queryByRole("button")).not.toBeInTheDocument();
    },
  );
});
