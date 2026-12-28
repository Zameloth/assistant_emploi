import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import type { components } from "@/api/schema";
import { afficher } from "@/test-utils";

/** La SPA dans le panneau latéral de l'extension (#125) : `window.parent` est le panneau. */

const EXTENSION = "moz-extension://3f1c2b7a-5d4e-4c3b-9a8f-0123456789ab";
const CHROME = "chrome-extension://abcdefghijklmnopabcdefghijklmnop";
const PIXELIA = "Pixelia_2026-12-03";
const EMBRUN = "Embrun_2026-12-04";
const URL_OFFRE = "https://boards.greenhouse.io/pixelia/jobs/4000001";

type VueEnvoi = components["schemas"]["VueEnvoi"];
type Formulaire = components["schemas"]["Formulaire"];

const faux = vi.hoisted(() => ({
  origines: [] as string[],
  neko: null as string | null,
  refus: false,
  /** Retient la réponse aux gestes jusqu'à sa résolution. */
  attente: null as Promise<void> | null,
  appels: [] as string[],
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = decodeURIComponent(new URL(requete.url).pathname);
    faux.appels.push(`${requete.method} ${chemin}`);
    const [, dossier, reste = ""] = /^\/api\/candidatures\/([^/]+)(\/.*)?$/.exec(chemin) ?? [];
    if (chemin === "/api/navigateur")
      return Response.json({ url: faux.neko, origines_extension: faux.origines });
    if (chemin === "/api/candidatures") return Response.json([]);
    if (requete.method === "POST") await faux.attente;
    if (requete.method === "POST")
      return faux.refus
        ? Response.json({ detail: "refusé" }, { status: 409 })
        : new Response(null, { status: 204 });
    if (reste === "/envoi") return Response.json(envoi(dossier));
    if (reste === "/formulaire") return Response.json(formulaire(dossier));
    if (reste === "/relecture") return Response.json(relecture(dossier));
    return Response.json({ detail: "inconnu" }, { status: 404 });
  };
  return { api: creerClient(fetchFaux) };
});

const entreprise = (dossier: string) => dossier.split("_")[0];

const CHAMPS_USUELS: Formulaire["champs_usuels"] = {
  nom_complet: "Camille Martin",
  prenom: "Camille",
  nom: "Martin",
  email: "camille.martin@example.com",
  telephone: "Sur demande",
  linkedin: null,
  github: null,
  ville: "Paris",
  disponibilite: "Immédiate",
  mobilite: "Paris",
};

const envoi = (dossier: string): VueEnvoi => ({
  dossier,
  etat: "prete",
  entreprise: entreprise(dossier),
  intitule: "Ingénieur ML",
  url: URL_OFFRE,
  source_suggeree: "LinkedIn",
  pdfs: [],
  champs_usuels: CHAMPS_USUELS,
  lettre_en_texte: null,
  questions_indisponibles: null,
});

const formulaire = (dossier: string): Formulaire => ({
  dossier,
  etat: "prete",
  ouvert: true,
  champs_usuels: CHAMPS_USUELS,
  pretentions: {
    proposition: { montant: 43000, justification: "La cible.", fourchette: null },
    plancher: 38000,
    figees: null,
    retenues: 43000,
  },
  lettre_en_texte: null,
  lecture_page: null,
  pre_remplissage: null,
  questions: [],
});

const relecture = (dossier: string): components["schemas"]["Relecture"] => ({
  dossier,
  etat: "en_preparation",
  statut: "pret_a_relire",
  erreur: null,
  pdf: { cv: false, lettre: false },
  signalements: [],
  affirmations_etayees: [],
  rapport: null,
  passe_a_jour: true,
  passe_forcee: false,
  erreur_passe: null,
  accroche: null,
  modifications_de_contenu: [],
  surcharges: [],
  tours: 0,
  retour_en_cours: null,
  erreur_tour: null,
  retour_en_echec: null,
  motivation: null,
  cvaccroche: null,
  empreinte: "e1",
  version_precedente: null,
  interdits_proposes: [],
  faits_nouveaux: [],
  fiches_projet: [],
  pieges_anti_ia: [],
  motifs_de_refus: [],
  prete_possible: false,
});

let panneau: Window;
let envoyes: [unknown, string][];

/** Un message reçu par la SPA, par défaut du panneau. */
const dire = (data: unknown, { origin = EXTENSION, source = panneau } = {}) =>
  window.dispatchEvent(new MessageEvent("message", { data, origin, source }));

const montrer = async (dossier: string) => {
  await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
  dire({ type: "onglet", dossier });
  return screen.findByRole("complementary", { name: `Envoi ${entreprise(dossier)}` });
};

beforeEach(() => {
  Object.assign(faux, {
    origines: [EXTENSION, CHROME],
    neko: null,
    refus: false,
    attente: null,
    appels: [],
  });
  const cadre = document.body.appendChild(document.createElement("iframe"));
  panneau = cadre.contentWindow!;
  envoyes = [];
  vi.spyOn(panneau, "postMessage").mockImplementation(((message: unknown, origine: string) => {
    envoyes.push([message, origine]);
  }) as never);
  vi.stubGlobal("parent", panneau);
});
afterEach(() => {
  vi.unstubAllGlobals();
  document.querySelectorAll("iframe").forEach((i) => i.remove());
});

describe("la SPA dans le panneau de l'extension", () => {
  it("se présente aux seules origines configurées, puis affiche la Candidature de l'onglet", async () => {
    const { router } = await afficher("/candidatures");

    await montrer(PIXELIA);
    expect(envoyes).toEqual([
      [{ type: "pret" }, EXTENSION],
      [{ type: "pret" }, CHROME],
    ]);
    expect(router.state.location.search).toEqual({ dossier: PIXELIA, vue: "envoi" });

    await montrer(EMBRUN);
    expect(router.state.location.search).toEqual({ dossier: EMBRUN, vue: "envoi" });
  });

  it("garde l'écran quand l'onglet n'a pas de Candidature, ou que c'est déjà la sienne", async () => {
    const { router } = await afficher(`/candidatures?dossier=${PIXELIA}&vue=formulaire`);
    await waitFor(() => expect(envoyes).not.toEqual([]));

    dire({ type: "onglet", dossier: null });
    dire({ type: "onglet", dossier: PIXELIA });
    await new Promise((r) => setTimeout(r, 20));

    expect(router.state.location.search).toEqual({ dossier: PIXELIA, vue: "formulaire" });
  });

  it("« Ouvrir l'Offre » passe par l'extension, sans ordre à Neko", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    const bouton = await within(vue).findByRole("button", { name: "Ouvrir l'Offre" });
    await userEvent.click(bouton);
    expect(envoyes.at(-1)).toEqual([
      { type: "ouvrir", dossier: PIXELIA, url: URL_OFFRE },
      EXTENSION,
    ]);
    expect(bouton).toBeDisabled();

    dire({ type: "ouverture", dossier: PIXELIA, erreur: null });
    await waitFor(() => expect(bouton).toBeEnabled());
    expect(faux.appels.filter((a) => a.startsWith("POST"))).toEqual([]);
  });

  it("dit pourquoi l'Offre ne s'est pas ouverte", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    await userEvent.click(await within(vue).findByRole("button", { name: "Ouvrir l'Offre" }));
    dire({ type: "ouverture", dossier: PIXELIA, erreur: "Lien refusé." });

    expect(await within(vue).findByRole("alert")).toHaveTextContent("Lien refusé.");
  });

  it("n'y montre rien de ce qui agit sur Neko", async () => {
    faux.neko = "https://aspire.example.ts.net:8445";
    await afficher("/candidatures", 1280);
    const vue = await montrer(PIXELIA);
    await within(vue).findByRole("region", { name: "Questions de formulaire" });

    for (const name of ["Ouvrir dans le navigateur supervisé", "Pré-remplir", "Lire cette page"])
      expect(within(vue).queryByRole("button", { name })).toBeNull();
    expect(within(vue).queryByRole("link", { name: "Ouvrir l'Offre" })).toBeNull();
  });

  it("« Je l'ai envoyé » ferme l'onglet de la Candidature, une fois l'envoi enregistré", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    await userEvent.click(await within(vue).findByRole("button", { name: "Je l'ai envoyé" }));

    await waitFor(() =>
      expect(envoyes.at(-1)).toEqual([{ type: "fermer", dossier: PIXELIA }, EXTENSION]),
    );
    expect(faux.appels).toContain(`POST /api/candidatures/${PIXELIA}/envoi`);
  });

  it("un envoi refusé ne ferme rien", async () => {
    faux.refus = true;
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    await userEvent.click(await within(vue).findByRole("button", { name: "Je l'ai envoyé" }));

    expect(await within(vue).findByRole("alert")).toHaveTextContent("refusé");
    expect(envoyes.map(([m]) => (m as { type: string }).type)).not.toContain("fermer");
  });

  it("l'abandon ferme l'onglet de la Candidature", async () => {
    await afficher(`/candidatures?dossier=${PIXELIA}&vue=relecture`);
    await waitFor(() => expect(envoyes).not.toEqual([]));
    dire({ type: "onglet", dossier: PIXELIA });

    await userEvent.click(await screen.findByRole("button", { name: "Abandonner" }));
    await userEvent.click(screen.getByRole("button", { name: /^Confirmer l'abandon/ }));

    await waitFor(() =>
      expect(envoyes.at(-1)).toEqual([{ type: "fermer", dossier: PIXELIA }, EXTENSION]),
    );
  });

  it.each(["envoi", "relecture"])(
    "changer d'onglet pendant le geste (%s) ferme quand même le bon, et garde l'écran du nouveau",
    async (vue) => {
      const { router } = await afficher("/candidatures");
      await montrer(EMBRUN);
      await montrer(PIXELIA);
      let repondre = () => {};
      faux.attente = new Promise((r) => (repondre = r));
      if (vue === "relecture") {
        await router.navigate({ to: "/candidatures", search: { dossier: PIXELIA, vue } });
        await userEvent.click(await screen.findByRole("button", { name: "Abandonner" }));
        await userEvent.click(screen.getByRole("button", { name: /^Confirmer l'abandon/ }));
      } else {
        await userEvent.click(await screen.findByRole("button", { name: "Je l'ai envoyé" }));
      }

      await montrer(EMBRUN);
      repondre();

      await waitFor(() =>
        expect(envoyes.at(-1)).toEqual([{ type: "fermer", dossier: PIXELIA }, EXTENSION]),
      );
      await new Promise((r) => setTimeout(r, 50));
      expect(router.state.location.search).toEqual({ dossier: EMBRUN, vue: "envoi" });
    },
  );

  it("ne reporte pas la saisie d'une Candidature sur celle d'un autre onglet", async () => {
    await afficher("/candidatures");
    await montrer(EMBRUN);
    await montrer(PIXELIA);
    const source = await screen.findByRole("textbox", { name: "Source utilisée" });
    await userEvent.clear(source);
    await userEvent.type(source, "Cooptation");

    const autre = await montrer(EMBRUN);

    expect(within(autre).getByRole("textbox", { name: "Source utilisée" })).toHaveValue("LinkedIn");
  });

  it("n'écoute que le panneau : ni une autre origine, ni une autre fenêtre", async () => {
    const { router } = await afficher("/candidatures");
    await waitFor(() => expect(envoyes).not.toEqual([]));

    dire({ type: "onglet", dossier: PIXELIA }, { origin: "https://evil.example.test" });
    dire({ type: "onglet", dossier: PIXELIA }, { source: window });
    await new Promise((r) => setTimeout(r, 20));

    expect(router.state.location.search).toEqual({});
  });

  it("sans origine configurée, ne parle à personne", async () => {
    faux.origines = [];
    await afficher("/candidatures");
    await waitFor(() => expect(faux.appels).toContain("GET /api/navigateur"));
    await new Promise((r) => setTimeout(r, 20));

    expect(envoyes).toEqual([]);
  });
});

it("hors du panneau, la SPA ne cherche pas d'extension", async () => {
  vi.stubGlobal("parent", window);
  await afficher("/candidatures");
  await new Promise((r) => setTimeout(r, 20));

  expect(faux.appels).not.toContain("GET /api/navigateur");
});
