import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { afficher } from "@/test-utils";

const CLE_PUBLIQUE = "BCLEPUBLIQUE";

/** Un navigateur qui sait faire du push : `permission` est ce que `Notification` répond. */
function navigateurAvecPush(permission: NotificationPermission, abonne = false) {
  const souscription = {
    endpoint: "https://push.example/a",
    toJSON: () => ({ endpoint: "https://push.example/a", keys: { p256dh: "cp", auth: "ca" } }),
    unsubscribe: vi.fn(async () => {
      etat.souscription = null;
      return true;
    }),
  };
  const etat: { souscription: typeof souscription | null } = { souscription: null };
  if (abonne) etat.souscription = souscription;
  const pushManager = {
    getSubscription: vi.fn(async () => etat.souscription),
    subscribe: vi.fn(
      async (_options: PushSubscriptionOptionsInit) => (etat.souscription = souscription),
    ),
  };
  const requestPermission = vi.fn(async () => {
    return "granted" as NotificationPermission;
  });
  const etatNotification = { permission, requestPermission };
  vi.stubGlobal("Notification", etatNotification);
  vi.stubGlobal("PushManager", class {});
  Object.defineProperty(navigator, "serviceWorker", {
    configurable: true,
    value: { ready: Promise.resolve({ pushManager }) },
  });
  return { pushManager, souscription, requestPermission };
}

function serveur(reponses: Record<string, () => Response> = {}) {
  const appels: { methode: string; chemin: string; corps: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (entree: Request) => {
      const chemin = new URL(entree.url).pathname;
      const texte = await entree.clone().text();
      appels.push({ methode: entree.method, chemin, corps: texte ? JSON.parse(texte) : undefined });
      const reponse = reponses[`${entree.method} ${chemin}`];
      if (reponse) return reponse();
      if (chemin === "/api/push/cle-publique") return Response.json({ cle: CLE_PUBLIQUE });
      if (chemin === "/api/push/test") return Response.json({ envoyees: 1, purgees: 0 });
      return new Response(null, { status: 201 });
    }),
  );
  return appels;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("réglages : notifications", () => {
  it("demande la permission sur un geste, s'abonne et enregistre l'abonnement", async () => {
    const { pushManager, requestPermission } = navigateurAvecPush("default");
    const appels = serveur();
    await afficher("/reglages");

    expect(requestPermission).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "Activer les notifications" }));

    await waitFor(() =>
      expect(appels.find((a) => a.chemin === "/api/push/abonnements")?.corps).toEqual({
        endpoint: "https://push.example/a",
        keys: { p256dh: "cp", auth: "ca" },
        libelle: expect.any(String),
      }),
    );
    expect(requestPermission).toHaveBeenCalledOnce();
    const options = pushManager.subscribe.mock.calls[0][0];
    expect(options.userVisibleOnly).toBe(true);
    expect(options.applicationServerKey).toBeInstanceOf(Uint8Array);
    expect(
      await screen.findByRole("button", { name: "Envoyer une notification de test" }),
    ).toBeVisible();
  });

  it("un appareil déjà abonné propose la notification de test et dit combien d'appareils l'ont reçue", async () => {
    navigateurAvecPush("granted", true);
    const appels = serveur();
    await afficher("/reglages");

    await userEvent.click(
      await screen.findByRole("button", { name: "Envoyer une notification de test" }),
    );

    expect(await screen.findByRole("status")).toHaveTextContent("1 appareil(s) notifié(s).");
    expect(appels.some((a) => a.methode === "POST" && a.chemin === "/api/push/test")).toBe(true);
    expect(screen.queryByRole("button", { name: "Activer les notifications" })).toBeNull();
  });

  it("n'enregistre rien quand la permission est refusée", async () => {
    const { requestPermission, pushManager } = navigateurAvecPush("default");
    requestPermission.mockResolvedValue("denied");
    const appels = serveur();
    await afficher("/reglages");

    await userEvent.click(await screen.findByRole("button", { name: "Activer les notifications" }));

    await waitFor(() => expect(requestPermission).toHaveBeenCalled());
    expect(pushManager.subscribe).not.toHaveBeenCalled();
    expect(appels.filter((a) => a.chemin === "/api/push/abonnements")).toEqual([]);
  });

  it("explique la marche à suivre quand le navigateur ne gère pas le push", async () => {
    serveur();
    await afficher("/reglages");

    expect(await screen.findByText(/écran d'accueil/)).toBeVisible();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("désactive les notifications : désabonne l'appareil puis prévient le serveur", async () => {
    const { souscription } = navigateurAvecPush("granted", true);
    const appels = serveur();
    await afficher("/reglages");

    await userEvent.click(
      await screen.findByRole("button", { name: "Désactiver les notifications" }),
    );

    expect(await screen.findByRole("button", { name: "Activer les notifications" })).toBeVisible();
    expect(souscription.unsubscribe).toHaveBeenCalledOnce();
    expect(appels.find((a) => a.methode === "DELETE")).toMatchObject({
      chemin: "/api/push/abonnements",
      corps: { endpoint: "https://push.example/a" },
    });
  });
});
