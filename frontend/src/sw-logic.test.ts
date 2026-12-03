import { afficherNotification, clicSurNotification, type ClientFenetre } from "@/sw-logic";

describe("réception d'un push", () => {
  it("affiche le titre et le corps, et garde l'URL pour le clic", () => {
    const donnees = JSON.stringify({ titre: "Digest", corps: "3 nouvelles Offres", url: "/offres/12" });

    expect(afficherNotification(donnees)).toEqual({
      titre: "Digest",
      options: { body: "3 nouvelles Offres", data: { url: "/offres/12" }, icon: "/icons/icon-192.png" },
    });
  });

  it("affiche une notification générique si la charge est absente ou illisible", () => {
    for (const charge of [null, "pas du json"]) {
      expect(afficherNotification(charge).titre).toBe("Assistant emploi");
    }
  });

  it("ignore une URL extérieure à l'application : la notification mène à l'accueil", () => {
    const donnees = JSON.stringify({ titre: "t", corps: "c", url: "https://evil.example/x" });

    expect(afficherNotification(donnees).options.data.url).toBe("/");
  });
});

function fenetre(url: string): ClientFenetre & { appels: string[] } {
  const appels: string[] = [];
  return {
    url: `https://app.example${url}`,
    appels,
    focus: async () => {
      appels.push("focus");
    },
    navigate: async (cible: string) => {
      appels.push(`navigate ${cible}`);
    },
  };
}

describe("clic sur une notification", () => {
  it("passe au premier plan la PWA déjà ouverte et la mène à la route profonde", async () => {
    const ouverte = fenetre("/tri");
    const ouvrir = vi.fn();

    await clicSurNotification("/offres/12", [ouverte], ouvrir);

    expect(ouverte.appels).toEqual(["navigate /offres/12", "focus"]);
    expect(ouvrir).not.toHaveBeenCalled();
  });

  it("ouvre une fenêtre sur la route profonde quand l'application est fermée", async () => {
    const ouvrir = vi.fn();

    await clicSurNotification("/offres/12", [], ouvrir);

    expect(ouvrir).toHaveBeenCalledWith("/offres/12");
  });
});
