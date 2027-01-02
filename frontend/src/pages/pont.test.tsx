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
  /** Le dernier corps envoyé à l'app. */
  corps: null as unknown,
  lecture: null as unknown,
  /** L'Offre sans texte complet de chaque adresse d'onglet. */
  offres: {} as Record<string, unknown>,
  /** L'Offre à laquelle l'app propose de rattacher chaque adresse d'onglet. */
  aRattacher: {} as Record<string, unknown>,
  /** La réponse au rattachement. */
  rattachement: null as (() => Response) | null,
  /** L'aperçu de la fusion, et la réponse à sa confirmation. */
  apercu: null as unknown,
  fusion: null as (() => Response) | null,
  /** La réponse de `/api/tri`. */
  tri: null as unknown,
  /** La réponse de `/api/labels`. */
  labels: null as unknown,
  /** La réponse à la pose du texte. */
  pose: null as (() => Response) | null,
  /** Les étapes de « Pré-remplir » : la réponse de chacune, puis le corps qu'elle a reçu. */
  etapes: {} as Record<string, () => Response>,
  recus: {} as Record<string, unknown>,
}));

vi.mock("@/api/client", async (original) => {
  const { creerClient } = await original<typeof import("@/api/client")>();
  const fetchFaux = async (requete: Request) => {
    const chemin = decodeURIComponent(new URL(requete.url).pathname);
    faux.appels.push(`${requete.method} ${chemin}`);
    const [, dossier, reste = ""] = /^\/api\/candidatures\/([^/]+)(\/.*)?$/.exec(chemin) ?? [];
    if (chemin === "/api/navigateur")
      return Response.json({ url: faux.neko, origines_extension: faux.origines });
    if (chemin === "/api/tri" && faux.tri) return Response.json(faux.tri);
    if (chemin === "/api/labels" && faux.labels) return Response.json(faux.labels);
    if (chemin === "/api/candidatures") return Response.json([]);
    if (requete.method === "POST") {
      faux.corps = await requete.json().catch(() => null);
      await faux.attente;
    }
    if (chemin === "/api/navigateur/offre")
      return Response.json(faux.offres[(faux.corps as { url: string }).url] ?? null);
    if (chemin === "/api/navigateur/offre/a-rattacher")
      return Response.json(faux.aRattacher[(faux.corps as { url: string }).url] ?? null);
    if (chemin === "/api/navigateur/offre/rattachement") return faux.rattachement!();
    if (chemin === "/api/navigateur/offre/texte") return faux.pose!();
    if (/^\/api\/offres\/\d+\/fusion$/.test(chemin))
      return requete.method === "POST" ? faux.fusion!() : Response.json(faux.apercu);
    const etape = /^\/pre-remplissage\/(.+)$/.exec(reste)?.[1];
    if (etape && faux.etapes[etape]) {
      faux.recus[etape] = faux.corps;
      return faux.etapes[etape]();
    }
    if (reste === "/envoi/pdf/cv") return new Response("%PDF-é");
    if (chemin === "/api/navigateur/instantanes" && !faux.refus)
      return Response.json({ instantane: "20261228-103000_boards.greenhouse.io" }, { status: 201 });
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
  offre_id: 4,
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
  questions_a_choix: [],
  lecture_page: faux.lecture as Formulaire["lecture_page"],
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
    corps: null,
    lecture: null,
    offres: {},
    aRattacher: {},
    rattachement: null,
    apercu: null,
    fusion: null,
    tri: null,
    labels: null,
    pose: null,
    etapes: {},
    recus: {},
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
    // Notée : c'est à elle que le panneau proposera de rattacher la page de l'entreprise (#152).
    expect(faux.appels.filter((a) => a.startsWith("POST"))).toEqual([
      "POST /api/offres/4/ouverture",
    ]);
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

    const name = "Ouvrir dans le navigateur supervisé";
    expect(within(vue).queryByRole("button", { name })).toBeNull();
    expect(within(vue).queryByRole("link", { name: "Ouvrir l'Offre" })).toBeNull();
  });

  const LECTURE = {
    page: { url: URL_OFFRE, titre: "Postuler", champs: [] },
    repli: null,
    cadres_ignores: ["boards.greenhouse.io"],
  };

  it("« Lire cette page » fait lire l'extension, et donne la page à l'app telle quelle", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    const bouton = await within(vue).findByRole("button", { name: "Lire cette page" });
    await userEvent.click(bouton);
    expect(envoyes.at(-1)).toEqual([{ type: "lire", dossier: PIXELIA }, EXTENSION]);
    expect(bouton).toBeDisabled();
    dire({ type: "lecture", dossier: PIXELIA, erreur: null, lecture: LECTURE });

    await waitFor(() =>
      expect(faux.appels).toContain(`POST /api/candidatures/${PIXELIA}/questions/page`),
    );
    expect(faux.corps).toEqual(LECTURE);
    expect(faux.appels).not.toContain(`POST /api/candidatures/${PIXELIA}/questions/lecture`);
    await waitFor(() => expect(bouton).toBeEnabled());
  });

  it("dit pourquoi l'extension n'a pas pu lire la page, sans rien envoyer à l'app", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    await userEvent.click(await within(vue).findByRole("button", { name: "Lire cette page" }));
    dire({ type: "lecture", dossier: PIXELIA, erreur: "Cliquez sur l'icône.", lecture: null });

    expect(await within(vue).findByRole("alert")).toHaveTextContent("Cliquez sur l'icône.");
    expect(faux.appels.filter((a) => a.startsWith("POST"))).toEqual([]);
  });

  it("une extension qui ne répond pas (trop ancienne) ne bloque pas le bouton", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);
    const bouton = await within(vue).findByRole("button", { name: "Lire cette page" });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    try {
      await userEvent.click(bouton);
      await vi.advanceTimersByTimeAsync(20_000);

      expect(await within(vue).findByRole("alert")).toHaveTextContent("ne répond pas");
      expect(bouton).toBeEnabled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("signale les cadres d'un autre site que l'extension n'a pas lus", async () => {
    faux.lecture = {
      etat: "lue",
      demandee_le: "2026-12-05T09:00:00Z",
      terminee_le: "2026-12-05T09:00:05Z",
      url: "https://pixelia.example.com/postuler",
      questions_trouvees: 0,
      questions_ajoutees: 0,
      message: "Aucune Question de formulaire sur cette page.",
      repli: null,
      cadres_ignores: ["boards.greenhouse.io"],
    };
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);

    expect(await within(vue).findByText(/^Aucune Question de formulaire/)).toHaveTextContent(
      "Cadre non lu : boards.greenhouse.io.",
    );
  });

  it("« Enregistrer cette page » range les cadres lus par l'extension", async () => {
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);
    const cadres = [{ url: URL_OFFRE, html: "<html></html>" }];

    await userEvent.click(
      await within(vue).findByRole("button", { name: "Enregistrer cette page" }),
    );
    expect(envoyes.at(-1)).toEqual([{ type: "enregistrer", dossier: PIXELIA }, EXTENSION]);
    dire({
      type: "instantane",
      dossier: PIXELIA,
      erreur: null,
      instantane: {
        cadres,
        repli: "Onglet actif lu : l'onglet de cette Candidature est fermé.",
        cadres_ignores: ["a.example"],
      },
    });

    const etat = await within(vue).findByText(/20261228-103000_boards.greenhouse.io/);
    expect(etat).toHaveTextContent("Onglet actif lu");
    expect(etat).toHaveTextContent("Cadre non lu : a.example.");
    expect(faux.corps).toEqual({ cadres });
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

describe("« Pré-remplir » par l'extension", () => {
  const champs = (rempli: boolean) => [
    { index: 0, sorte: "texte", identifiant: "first_name", libelle: "First Name", rempli },
  ];
  const INVENTAIRE = { page: URL_OFFRE, cadre: URL_OFFRE, champs: champs(false), repli: "Repli." };
  const CV = { index: 4, cle: "resume", document: "cv", nom: "CV Camille.pdf" };
  const CONSIGNE = { index: 0, cle: "first_name", valeur: "Camille", etat: "rempli" };
  const BILAN = {
    etat: "fait",
    demande_le: "2026-12-05T09:00:00Z",
    champs: [{ index: 0, libelle: "First Name", etat: "rempli" }],
  };
  const pas = (type: string) => (envoyes.at(-1)?.[0] as { type: string }).type === type;
  const attendre = (type: string) => waitFor(() => expect(pas(type)).toBe(true));
  const remplissages = () =>
    envoyes.map(([m]) => m as { type: string }).filter(({ type }) => type === "remplir");

  async function demander() {
    faux.etapes = {
      fichiers: () => Response.json({ fichiers: [CV], attente: 4 }),
      consignes: () => Response.json([CONSIGNE]),
      bilan: () => Response.json(BILAN),
    };
    await afficher("/candidatures");
    const vue = await montrer(PIXELIA);
    const bouton = await within(vue).findByRole("button", { name: "Pré-remplir" });
    await userEvent.click(bouton);
    await attendre("inventorier");
    return { vue, bouton };
  }

  it("fait appliquer le plan de l'app par l'extension, puis lui fait montrer le bilan", async () => {
    const { bouton } = await demander();
    expect(envoyes.at(-1)).toEqual([{ type: "inventorier", dossier: PIXELIA }, EXTENSION]);
    expect(bouton).toBeDisabled();

    dire({ type: "inventaire", dossier: PIXELIA, erreur: null, inventaire: INVENTAIRE });
    await waitFor(() => expect(remplissages()).toHaveLength(1));
    const cadre = { page: URL_OFFRE, cadre: URL_OFFRE, avant: champs(false) };
    expect(faux.recus.fichiers).toEqual(cadre);
    // Le PDF part en base64, octet pour octet (« é » en fait deux).
    expect(remplissages()[0]).toEqual({
      type: "remplir",
      dossier: PIXELIA,
      plan: {
        fichiers: [{ index: 4, nom: "CV Camille.pdf", contenu: "JVBERi3DqQ==" }],
        attente: 4,
        consignes: [],
      },
    });

    dire({ type: "remplissage", dossier: PIXELIA, erreur: null, champs: champs(false) });
    await waitFor(() => expect(remplissages()).toHaveLength(2));
    expect(faux.recus.consignes).toEqual({ ...cadre, champs: champs(false) });
    expect(remplissages()[1]).toEqual({
      type: "remplir",
      dossier: PIXELIA,
      plan: { fichiers: [], attente: 0, consignes: [{ index: 0, valeur: "Camille" }] },
    });

    dire({ type: "remplissage", dossier: PIXELIA, erreur: null, champs: champs(true) });
    await attendre("marquer");
    expect(faux.recus.bilan).toEqual({
      ...cadre,
      apres: champs(true),
      fichiers: [CV],
      consignes: [CONSIGNE],
      repli: "Repli.",
    });
    expect(envoyes.at(-1)).toEqual([
      { type: "marquer", dossier: PIXELIA, etats: [{ index: 0, etat: "rempli" }] },
      EXTENSION,
    ]);
    await waitFor(() => expect(bouton).toBeEnabled());
    // Rien n'est demandé au `pilote`.
    expect(faux.appels).not.toContain(`POST /api/candidatures/${PIXELIA}/pre-remplissage`);
  });

  it("dit le refus de l'extension, sans rien demander à l'app", async () => {
    const { vue } = await demander();

    dire({
      type: "inventaire",
      dossier: PIXELIA,
      erreur: "Pas de pré-remplissage sur LinkedIn.",
      inventaire: null,
    });

    expect(await within(vue).findByRole("alert")).toHaveTextContent("sur LinkedIn");
    expect(faux.recus).toEqual({});
  });

  it("dit le refus de l'app, sans rien faire écrire", async () => {
    const { vue } = await demander();
    faux.etapes.fichiers = () => Response.json({ detail: "Candidature close." }, { status: 409 });

    dire({ type: "inventaire", dossier: PIXELIA, erreur: null, inventaire: INVENTAIRE });

    expect(await within(vue).findByRole("alert")).toHaveTextContent("Candidature close.");
    expect(remplissages()).toEqual([]);
  });
});

describe("« Lire cette Offre »", () => {
  const LINKEDIN = "https://www.linkedin.com/jobs/view/4000000001/";
  const PAGE = { url: LINKEDIN, json_ld: [], description: "<p>Le poste.</p>" };
  const LIRE = { name: "Lire cette Offre" };
  const offre = (url_ats: string | null = null) => ({
    offre_id: 7,
    entreprise: "Pixelia",
    titre: "Data Scientist",
    url_ats,
  });
  const surLaPage = async (url: string | null) => {
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url });
  };
  const proposition = () => screen.findByRole("region", { name: "Offre de l'onglet" });
  const pasDeProposition = async () => {
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("region", { name: "Offre de l'onglet" })).toBeNull();
  };

  it("sur l'onglet d'une Offre sans texte complet, la lit et donne la page à l'app", async () => {
    faux.offres = { [LINKEDIN]: offre() };
    faux.pose = () => Response.json({ offre_id: 7, adequation_relancee: true });
    await afficher("/tri");
    await surLaPage(LINKEDIN);

    const vue = await proposition();
    expect(vue).toHaveTextContent("Data Scientist");
    expect(vue).toHaveTextContent("Pixelia");
    expect(faux.appels).not.toContain("POST /api/navigateur/offre/texte"); // pas sans geste
    await userEvent.click(within(vue).getByRole("button", LIRE));
    expect(envoyes.at(-1)).toEqual([{ type: "lire_offre", url: LINKEDIN }, EXTENSION]);
    dire({ type: "offre_lue", url: LINKEDIN, erreur: null, offre: PAGE });

    expect(await within(vue).findByRole("status")).toHaveTextContent("Adéquation relancée");
    expect(faux.corps).toEqual(PAGE);
    expect(within(vue).queryByRole("button", LIRE)).toBeNull();
  });

  it("dit quand l'Adéquation n'est pas relancée", async () => {
    faux.offres = { [LINKEDIN]: offre() };
    faux.pose = () => Response.json({ offre_id: 7, adequation_relancee: false });
    await afficher("/tri");
    await surLaPage(LINKEDIN);
    const vue = await proposition();
    await userEvent.click(within(vue).getByRole("button", LIRE));
    dire({ type: "offre_lue", url: LINKEDIN, erreur: null, offre: PAGE });

    expect(await within(vue).findByRole("status")).toHaveTextContent("inchangée");
  });

  it("ne propose rien ailleurs, ni quand l'Offre a déjà son texte", async () => {
    faux.offres = { [LINKEDIN]: offre() };
    await afficher("/tri");
    await surLaPage("https://boards.greenhouse.io/pixelia/jobs/4000001");
    await waitFor(() => expect(faux.appels).toContain("POST /api/navigateur/offre"));
    await pasDeProposition();

    dire({ type: "page", url: LINKEDIN });
    await proposition();
    dire({ type: "page", url: null });
    await pasDeProposition();
  });

  it("sur LinkedIn, oriente vers l'ATS connu ; LinkedIn ne reste qu'en dernier recours", async () => {
    faux.offres = { [LINKEDIN]: offre(URL_OFFRE) };
    await afficher("/tri");
    await surLaPage(LINKEDIN);

    const vue = await proposition();
    const lien = within(vue).getByRole("link", { name: "Ouvrir l'Offre sur son ATS" });
    expect(lien).toHaveAttribute("href", URL_OFFRE);
    expect(lien).toHaveAttribute("target", "_blank");
    expect(within(vue).queryByRole("button", LIRE)).toBeNull();
    expect(within(vue).getByRole("button", { name: "Lire quand même sur LinkedIn" })).toBeEnabled();
  });

  it("dit pourquoi la lecture a échoué, chez l'extension puis chez l'app", async () => {
    faux.offres = { [LINKEDIN]: offre() };
    faux.pose = () => Response.json({ detail: "Aucune description." }, { status: 422 });
    await afficher("/tri");
    await surLaPage(LINKEDIN);
    const vue = await proposition();

    await userEvent.click(within(vue).getByRole("button", LIRE));
    dire({ type: "offre_lue", url: LINKEDIN, erreur: "Cliquez sur l'icône.", offre: null });
    expect(await within(vue).findByRole("alert")).toHaveTextContent("Cliquez sur l'icône.");
    expect(faux.appels).not.toContain("POST /api/navigateur/offre/texte");

    await userEvent.click(within(vue).getByRole("button", LIRE));
    dire({ type: "offre_lue", url: LINKEDIN, erreur: null, offre: PAGE });
    await waitFor(() =>
      expect(within(vue).getByRole("alert")).toHaveTextContent("Aucune description."),
    );
  });
});

describe("« Rattacher cette page »", () => {
  const CARRIERE = "https://carrieres.example.com/offres/7";
  const PAGE = { url: CARRIERE, json_ld: ["{}"], description: null };
  const RATTACHER = { name: "Rattacher cette page à Data Scientist, Pixelia" };
  const EMBRUN = { offre_id: 9, entreprise: "Embrun", titre: "Ingénieur ML" };
  const aRattacher = (deja_celle_de: unknown = null) => ({
    offre_id: 7,
    entreprise: "Pixelia",
    titre: "Data Scientist",
    deja_celle_de,
  });
  const surLaPage = async (url = CARRIERE) => {
    await afficher("/candidatures");
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url });
  };
  const proposition = () => screen.findByRole("region", { name: "Page à rattacher" });
  const lectures = () =>
    envoyes.filter(([message]) => (message as { type: string }).type === "lire_offre");
  const rattacher = async (vue: HTMLElement) => {
    await userEvent.click(within(vue).getByRole("button", RATTACHER));
    dire({ type: "offre_lue", url: CARRIERE, erreur: null, offre: PAGE });
  };

  it("montre l'Offre, puis lit et rattache la page, sur le geste seulement", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher() };
    faux.rattachement = () => Response.json({ offre_id: 7, adequation_relancee: true });
    await surLaPage();

    const vue = await proposition();
    expect(vue).toHaveTextContent("Data Scientist, Pixelia");
    await new Promise((r) => setTimeout(r, 30));
    expect(lectures()).toEqual([]);
    expect(faux.appels).not.toContain("POST /api/navigateur/offre/rattachement");

    await rattacher(vue);

    const etat = await within(vue).findByRole("status");
    expect(etat).toHaveTextContent(
      "Page rattachée à Data Scientist, Pixelia. Adéquation relancée.",
    );
    expect(lectures()).toEqual([[{ type: "lire_offre", url: CARRIERE }, EXTENSION]]);
    expect(faux.corps).toEqual({ offre_id: 7, page: PAGE });
  });

  it("ne dit rien de l'Adéquation quand elle n'est pas relancée (Offre à l'aveugle)", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher() };
    faux.rattachement = () => Response.json({ offre_id: 7, adequation_relancee: false });
    await surLaPage();
    const vue = await proposition();
    await rattacher(vue);

    expect(await within(vue).findByRole("status")).toHaveTextContent("Page rattachée");
    expect(vue).not.toHaveTextContent("Adéquation");
  });

  it("ne propose rien si aucune Offre n'a été ouverte, ni sur l'app elle-même", async () => {
    await surLaPage();
    await waitFor(() => expect(faux.appels).toContain("POST /api/navigateur/offre/a-rattacher"));
    const deLApp = `${window.location.origin}/tri`;
    faux.aRattacher = { [deLApp]: aRattacher() };
    dire({ type: "page", url: deLApp });
    await new Promise((r) => setTimeout(r, 30));

    expect(screen.queryByRole("region", { name: "Page à rattacher" })).toBeNull();
    expect(lectures()).toEqual([]);
  });

  it("l'Offre à lire de la page passe avant le rattachement", async () => {
    faux.offres = { [CARRIERE]: { ...EMBRUN, url_ats: null } };
    faux.aRattacher = { [CARRIERE]: aRattacher(EMBRUN) };
    await surLaPage();

    await screen.findByRole("button", { name: "Lire cette Offre" });
    expect(faux.appels).not.toContain("POST /api/navigateur/offre/a-rattacher");
  });

  it("la page d'une autre Offre ne se rattache pas : un lien vers celle-ci, ou la fusion", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher(EMBRUN) };
    await surLaPage();

    const vue = await proposition();
    const lien = within(vue).getByRole("link", { name: "Ingénieur ML, Embrun" });
    expect(lien).toHaveAttribute("href", "/offres/9");
    expect(
      within(vue)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual(["Fusionner"]);
  });

  it("de même si l'app le découvre au rattachement", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher() };
    faux.rattachement = () =>
      Response.json({ detail: "Déjà connue.", deja_celle_de: EMBRUN }, { status: 409 });
    await surLaPage();
    const vue = await proposition();
    await rattacher(vue);

    expect(await within(vue).findByRole("link", { name: "Ingénieur ML, Embrun" })).toHaveAttribute(
      "href",
      "/offres/9",
    );
    expect(vue).not.toHaveTextContent("Page rattachée");
  });

  it("dit pourquoi la page n'a pas été rattachée", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher() };
    faux.rattachement = () => Response.json({ detail: "Aucune description." }, { status: 422 });
    await surLaPage();
    const vue = await proposition();
    await rattacher(vue);

    expect(await within(vue).findByRole("alert")).toHaveTextContent("Aucune description.");
    expect(within(vue).getByRole("button", RATTACHER)).toBeEnabled();
  });

  it("au clic droit, propose sans rattacher", async () => {
    faux.aRattacher = { [CARRIERE]: aRattacher() };
    await surLaPage();
    dire({ type: "lecture_demandee", url: CARRIERE });

    await proposition();
    expect(screen.queryByText(/Aucune Offre à lire/)).toBeNull();
    expect(lectures()).toEqual([]);
  });
});

describe("« Fusionner »", () => {
  const CARRIERE = "https://carrieres.example.com/offres/7";
  const EMBRUN = { offre_id: 9, entreprise: "Embrun", titre: "Ingénieur ML" };
  const PIXELIA_VUE = { offre_id: 7, entreprise: "Pixelia", titre: "Data Scientist" };
  const apercu = (
    reste: Partial<components["schemas"]["FusionProposee"]> = {},
  ): components["schemas"]["FusionProposee"] => ({
    gardee: { ...EMBRUN, ville: "Lyon" },
    absorbee: { ...PIXELIA_VUE, ville: "Paris" },
    decision: null,
    refus: null,
    ...reste,
  });
  const CONFIRMER = { name: "Fusionner les deux Offres" };
  const fusions = () => faux.appels.filter((a) => a === "POST /api/offres/9/fusion");

  /** Le panneau sur la page d'Embrun, Pixelia ouverte en dernier, après « Fusionner ». */
  const demander = async (depuis = "/candidatures") => {
    faux.aRattacher = { [CARRIERE]: { ...PIXELIA_VUE, deja_celle_de: EMBRUN } };
    await afficher(depuis);
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url: CARRIERE });
    const vue = await screen.findByRole("region", { name: "Page à rattacher" });
    await userEvent.click(within(vue).getByRole("button", { name: "Fusionner" }));
    return vue;
  };

  it("montre les deux Offres et la décision gardée, et n'agit qu'après confirmation", async () => {
    faux.apercu = apercu({ decision: "ecartee" });
    faux.fusion = () => Response.json({ offre_id: 9, adequation_en_file: true });
    const vue = await demander();

    const confirmer = await within(vue).findByRole("button", CONFIRMER);
    expect(vue).toHaveTextContent("Offre gardée : Ingénieur ML, Embrun, Lyon");
    expect(vue).toHaveTextContent("Offre qui disparaît : Data Scientist, Pixelia, Paris");
    expect(vue).toHaveTextContent("Décision gardée : Pas intéressé");
    expect(vue).toHaveTextContent("ne s'annule pas");
    expect(fusions()).toEqual([]);

    // La page n'est plus à rattacher : le résultat reste affiché.
    faux.aRattacher = {};
    await userEvent.click(confirmer);

    const etat = await within(vue).findByRole("status");
    expect(etat).toHaveTextContent("Offres fusionnées");
    expect(etat).toHaveTextContent("Adéquation mise en file");
    expect(within(etat).getByRole("link", { name: "Ingénieur ML, Embrun" })).toHaveAttribute(
      "href",
      "/offres/9",
    );
    expect(fusions()).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 30));
    expect(etat).toBeInTheDocument();
  });

  it("dit qu'aucune décision n'est gardée, et « Annuler » ne fusionne rien", async () => {
    faux.apercu = apercu();
    const vue = await demander();
    await within(vue).findByRole("button", CONFIRMER);
    expect(vue).toHaveTextContent("Décision gardée : aucune");

    await userEvent.click(within(vue).getByRole("button", { name: "Annuler" }));

    expect(within(vue).queryByRole("button", CONFIRMER)).toBeNull();
    expect(within(vue).getByRole("button", { name: "Fusionner" })).toBeEnabled();
    expect(fusions()).toEqual([]);
  });

  it("une fusion refusée dit pourquoi, avec le lien vers l'autre Offre, sans confirmation", async () => {
    faux.apercu = apercu({ refus: "Les deux Offres ont chacune leur Candidature." });
    const vue = await demander();

    expect(await within(vue).findByRole("alert")).toHaveTextContent("chacune leur Candidature");
    expect(within(vue).getByRole("link", { name: "Ingénieur ML, Embrun" })).toHaveAttribute(
      "href",
      "/offres/9",
    );
    expect(within(vue).queryByRole("button", CONFIRMER)).toBeNull();
    expect(vue).not.toHaveTextContent("Décision gardée");
  });

  it("dit pourquoi une fusion confirmée a échoué", async () => {
    faux.apercu = apercu();
    faux.fusion = () => Response.json({ detail: "L'une est au golden set." }, { status: 409 });
    const vue = await demander();
    await userEvent.click(await within(vue).findByRole("button", CONFIRMER));

    expect(await within(vue).findByRole("alert")).toHaveTextContent("L'une est au golden set.");
    expect(vue).not.toHaveTextContent("Offres fusionnées");
  });

  it("envoie l'Offre qui disparaît", async () => {
    faux.apercu = apercu();
    let corps: unknown = null;
    faux.fusion = () => {
      corps = faux.corps;
      return Response.json({ offre_id: 9, adequation_en_file: false });
    };
    const vue = await demander();
    await userEvent.click(await within(vue).findByRole("button", CONFIRMER));

    expect(await within(vue).findByText(/Offres fusionnées/)).not.toHaveTextContent("Adéquation");
    expect(corps).toEqual({ absorbee: 7 });
  });
});

describe("« Lire cette Offre » au clic droit", () => {
  const PAGE = "https://www.hellowork.com/fr-fr/emplois/7.html";
  const LUE = { url: PAGE, json_ld: [], description: "<p>Le poste.</p>" };
  const lectures = () =>
    envoyes.filter(([message]) => (message as { type: string }).type === "lire_offre");
  const offre = (url_ats: string | null) => ({
    offre_id: 7,
    entreprise: "Pixelia",
    titre: "Data Scientist",
    url_ats,
  });
  const clicDroit = async () => {
    await afficher("/tri");
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url: PAGE });
    dire({ type: "lecture_demandee", url: PAGE });
  };

  it("lit l'Offre sans autre geste, une seule fois par clic", async () => {
    faux.offres = { [PAGE]: offre(null) };
    faux.pose = () => Response.json({ offre_id: 7, adequation_relancee: true });
    await clicDroit();

    await waitFor(() => expect(lectures()).toHaveLength(1));
    dire({ type: "offre_lue", url: PAGE, erreur: null, offre: LUE });
    expect(await screen.findByText(/Adéquation relancée/)).toBeInTheDocument();

    // L'onglet part, puis revient : pas de lecture sans nouveau geste.
    dire({ type: "page", url: null });
    await waitFor(() => expect(screen.queryByText(/Adéquation relancée/)).toBeNull());
    dire({ type: "page", url: PAGE });
    await screen.findByRole("button", { name: "Lire cette Offre" });
    expect(lectures()).toHaveLength(1);
  });

  it("ne relance pas une lecture qui a échoué, sauf à un nouveau clic", async () => {
    faux.offres = { [PAGE]: offre(null) };
    await clicDroit();
    await waitFor(() => expect(lectures()).toHaveLength(1));
    dire({ type: "offre_lue", url: PAGE, erreur: "Page inaccessible.", offre: null });
    expect(await screen.findByText("Page inaccessible.")).toBeInTheDocument();
    expect(lectures()).toHaveLength(1);

    dire({ type: "lecture_demandee", url: PAGE });
    await waitFor(() => expect(lectures()).toHaveLength(2));
  });

  it("si l'ATS est connu, y oriente au lieu de lire", async () => {
    faux.offres = { [PAGE]: offre(URL_OFFRE) };
    await clicDroit();

    await screen.findByRole("link", { name: "Ouvrir l'Offre sur son ATS" });
    expect(lectures()).toEqual([]);
  });

  it("dit quand la page n'est pas une Offre à lire", async () => {
    faux.offres = {};
    await clicDroit();

    expect(await screen.findByText(/Aucune Offre à lire sur cette page/)).toBeInTheDocument();
    expect(lectures()).toEqual([]);
  });
});

describe("la file « À lire » dans le panneau", () => {
  const page = (id: number) => `https://www.hellowork.com/fr-fr/emplois/${id}.html`;
  const aTrier = (id: number, entreprise: string): components["schemas"]["OffreDuTri"] => ({
    id,
    entreprise,
    titre: "Data Scientist",
    ville: "Paris",
    url: page(id),
    texte: null,
    texte_partiel: false,
    publiee_le: null,
    publiee_le_approximative: false,
    a_l_aveugle: false,
    adequation: {
      score: 60,
      verdict: "postuler_sous_condition",
      condition: "Lire le texte.",
      synthese: null,
      alerte_immediate: false,
      criteres: [],
      eliminations: [],
    },
  });
  const tri = (a_lire: number[]): components["schemas"]["PileDeTri"] => ({
    pile: [aTrier(7, "Pixelia"), aTrier(8, "Embrun"), aTrier(9, "Cobaltix")],
    a_lire,
    plus_tard: [],
    nb_passer: 0,
    nb_eliminees: 0,
  });
  const carte = (nom: RegExp) => screen.findByRole("article", { name: nom });

  /** La deuxième Offre de la file, sa page affichée dans l'onglet, et le clic sur « Lire ». */
  async function lireLaDeuxieme(erreur: string | null, avant?: () => Promise<void>) {
    faux.tri = tri([7, 8, 9]);
    faux.offres = {
      [page(8)]: { offre_id: 8, entreprise: "Embrun", titre: "Data Scientist", url_ats: null },
    };
    faux.pose = () => {
      faux.tri = tri([7, 9]);
      return Response.json({ offre_id: 8, adequation_relancee: true });
    };
    await afficher("/tri?file=a_lire");
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url: null });
    await carte(/Pixelia/);
    await userEvent.click(screen.getByRole("button", { name: "Suivante" }));
    await carte(/Embrun/);
    await avant?.();
    dire({ type: "page", url: page(8) });
    const lire = await screen.findByRole("button", { name: "Lire cette Offre" });
    // Rien n'est demandé à l'extension avant le geste.
    expect(envoyes.filter(([m]) => (m as { type: string }).type !== "pret")).toEqual([]);
    await userEvent.click(lire);
    const offre = erreur ? null : { url: page(8), json_ld: [], description: "<p>Le poste.</p>" };
    dire({ type: "offre_lue", url: page(8), erreur, offre });
  }

  it("l'Offre lue quitte la file, qui passe à la suivante", async () => {
    await lireLaDeuxieme(null);

    expect(await carte(/Cobaltix/)).toBeInTheDocument();
    expect(screen.getByText("Offre 2 sur 2")).toBeInTheDocument();
    expect(screen.queryByText(/La lecture se fait sur PC/)).not.toBeInTheDocument();
  });

  it("une Offre écartée, reprise puis lue laisse sa place à la suivante", async () => {
    await lireLaDeuxieme(null, async () => {
      await userEvent.click(screen.getByRole("button", { name: "Pas intéressé" }));
      await userEvent.click(await screen.findByRole("button", { name: "Annuler" }));
      await carte(/Embrun/);
    });

    expect(await screen.findByText("Offre 2 sur 2")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole("article")).toHaveLength(1));
    expect(await carte(/Cobaltix/)).toBeInTheDocument();
  });

  it("l'Offre dont la lecture a échoué y reste", async () => {
    await lireLaDeuxieme("Cliquez sur l'icône.");

    expect(await screen.findByRole("alert")).toHaveTextContent("Cliquez sur l'icône.");
    expect(await carte(/Embrun/)).toBeInTheDocument();
    expect(screen.getByText("Offre 2 sur 3")).toBeInTheDocument();
  });
});

describe("une Offre à l'aveugle sans texte, dans le panneau", () => {
  const PAGE = "https://www.hellowork.com/fr-fr/emplois/7.html";
  const aveugle = (id: number, entreprise: string, texte: string | null) => ({
    id,
    entreprise,
    titre: "Data Scientist",
    ville: "Paris",
    url: PAGE,
    texte,
    texte_partiel: false,
    a_l_aveugle: true,
  });
  const pileDuTri = (texte: string | null): components["schemas"]["PileDeTri"] => ({
    pile: [
      {
        ...aveugle(7, "Pixelia", texte),
        publiee_le: null,
        publiee_le_approximative: false,
        adequation: null,
      },
    ],
    a_lire: [],
    plus_tard: [],
    nb_passer: 0,
    nb_eliminees: 0,
  });
  const pileDesLabels = (
    ...pile: components["schemas"]["OffreSansAvis"][]
  ): components["schemas"]["PileDeLabels"] => ({
    pile,
    stratification: {
      go: 0,
      no_go: 0,
      eliminees: 0,
      no_go_total: 0,
      avec_pieges: 0,
      pieges_manquants: [],
      cible_go: 15,
      cible_no_go: 15,
      cible_eliminees: 10,
      atteinte: false,
    },
    illisibles: [],
  });

  /** Lit la page de l'Offre par « Lire cette Offre » ; `pose` : ce que l'app a, une fois lue. */
  async function lire(pose: () => void, erreur: string | null = null) {
    faux.offres = {
      [PAGE]: { offre_id: 7, entreprise: "Pixelia", titre: "Data Scientist", url_ats: null },
    };
    faux.pose = () => {
      pose();
      return Response.json({ offre_id: 7, adequation_relancee: false });
    };
    await waitFor(() => expect(envoyes).toContainEqual([{ type: "pret" }, EXTENSION]));
    dire({ type: "page", url: PAGE });
    await userEvent.click(await screen.findByRole("button", { name: "Lire cette Offre" }));
    const offre = erreur ? null : { url: PAGE, json_ld: [], description: "<p>Le poste.</p>" };
    dire({ type: "offre_lue", url: PAGE, erreur, offre });
  }

  it("au Tri : une fois lue, montre son texte, go et no-go", async () => {
    faux.tri = pileDuTri(null);
    await afficher("/tri");
    await screen.findByRole("button", { name: "Texte indisponible" });

    await lire(() => {
      faux.tri = pileDuTri("Un extrait…");
    });

    expect(await screen.findByText("Un extrait…")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: "Texte indisponible" })).toBeNull();
  });

  it("une lecture en échec la laisse à lire", async () => {
    faux.tri = pileDuTri(null);
    await afficher("/tri");
    await screen.findByRole("button", { name: "Texte indisponible" });

    await lire(() => {}, "Cliquez sur l'icône.");

    expect(await screen.findByRole("alert")).toHaveTextContent("Cliquez sur l'icône.");
    expect(screen.getByText(/« Lire cette Offre » en haut du panneau/)).toBeInTheDocument();
    expect(screen.queryByText(/La lecture se fait sur PC/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Go" })).toBeNull();
  });

  it("aux Labels : montre son texte sans perdre les gestes de la séance", async () => {
    const autre = aveugle(8, "Embrun", "Offre d'Embrun.");
    faux.labels = pileDesLabels(autre, aveugle(7, "Pixelia", null));
    await afficher("/labels");
    await userEvent.click(await screen.findByRole("button", { name: "Go" }));
    await screen.findByRole("article", { name: /Pixelia/ });

    await lire(() => {
      faux.labels = pileDesLabels(autre, aveugle(7, "Pixelia", "Le poste."));
    });

    expect(await screen.findByText("Le poste.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go" })).toBeEnabled();
    expect(screen.getByRole("progressbar")).toHaveAttribute("aria-valuetext", "1 sur 2");
  });
});

it("hors du panneau, la SPA ne cherche pas d'extension", async () => {
  vi.stubGlobal("parent", window);
  await afficher("/candidatures");
  await new Promise((r) => setTimeout(r, 20));

  expect(faux.appels).not.toContain("GET /api/navigateur");
});
