import { clicSurNotification, notificationDuPush, type ClientFenetre } from "@/sw-logic";

describe("réception d'un push", () => {
  it("affiche le titre et le corps, et garde l'URL pour le clic", () => {
    const donnees = JSON.stringify({
      titre: "Digest",
      corps: "3 nouvelles Offres",
      url: "/offres/12",
    });

    expect(notificationDuPush(donnees)).toEqual({
      titre: "Digest",
      options: {
        body: "3 nouvelles Offres",
        data: { url: "/offres/12" },
        icon: "/icons/icon-192.png",
      },
    });
  });

  it("affiche une notification générique si la charge est absente ou illisible", () => {
    for (const charge of [null, "pas du json"]) {
      expect(notificationDuPush(charge).titre).toBe("Assistant emploi");
    }
  });

  it("ignore une URL extérieure à l'application : la notification mène à l'accueil", () => {
    const donnees = JSON.stringify({ titre: "t", corps: "c", url: "https://evil.example/x" });

    expect(notificationDuPush(donnees).options.data.url).toBe("/");
  });
});

function fenetre(
  url: string,
  etat: Partial<ClientFenetre> = {},
  appels: string[] = [],
): ClientFenetre {
  return {
    url: `https://app.example${url}`,
    visibilityState: "hidden",
    focused: false,
    focus: async () => {
      appels.push(`focus ${url}`);
    },
    navigate: async (cible: string) => {
      appels.push(`navigate ${url} -> ${cible}`);
    },
    postMessage: (message: unknown) => {
      appels.push(`message ${url} ${JSON.stringify(message)}`);
    },
    ...etat,
  };
}

describe("clic sur une notification", () => {
  it("passe la PWA ouverte au premier plan d'abord, puis la mène à la route profonde", async () => {
    const appels: string[] = [];
    const ouvrir = vi.fn();

    await clicSurNotification("/offres/12", [fenetre("/tri", {}, appels)], ouvrir);

    expect(appels).toEqual(["focus /tri", "navigate /tri -> /offres/12"]);
    expect(ouvrir).not.toHaveBeenCalled();
  });

  it("choisit la fenêtre au premier plan parmi plusieurs", async () => {
    const appels: string[] = [];
    const fenetres = [
      fenetre("/labels", {}, appels),
      fenetre("/tri", { visibilityState: "visible", focused: true }, appels),
    ];

    await clicSurNotification("/offres/12", fenetres, vi.fn());

    expect(appels).toEqual(["focus /tri", "navigate /tri -> /offres/12"]);
  });

  it("ouvre une fenêtre sur la route profonde seulement quand aucune fenêtre n'existe", async () => {
    const ouvrir = vi.fn();

    await clicSurNotification("/offres/12", [], ouvrir);

    expect(ouvrir).toHaveBeenCalledWith("/offres/12");
  });

  it("charge le routeur de l'application de naviguer quand navigate est indisponible", async () => {
    const appels: string[] = [];
    const ouvrir = vi.fn();
    const sansNavigate = fenetre("/tri", { navigate: undefined }, appels);

    await clicSurNotification("/offres/12", [sansNavigate], ouvrir);

    expect(appels).toEqual(["focus /tri", 'message /tri {"type":"naviguer","url":"/offres/12"}']);
    expect(ouvrir).not.toHaveBeenCalled();
  });

  it("même repli quand navigate est rejeté, sans ouvrir de seconde fenêtre", async () => {
    const appels: string[] = [];
    const ouvrir = vi.fn();
    const rejet = fenetre("/tri", { navigate: () => Promise.reject(new Error("refusé")) }, appels);

    await clicSurNotification("/offres/12", [rejet], ouvrir);

    expect(appels).toEqual(["focus /tri", 'message /tri {"type":"naviguer","url":"/offres/12"}']);
    expect(ouvrir).not.toHaveBeenCalled();
  });

  it("navigue même si focus est refusé", async () => {
    const appels: string[] = [];
    const sansFocus = fenetre(
      "/tri",
      { focus: () => Promise.reject(new Error("pas d'activation")) },
      appels,
    );

    await clicSurNotification("/offres/12", [sansFocus], vi.fn());

    expect(appels).toEqual(["navigate /tri -> /offres/12"]);
  });
});
