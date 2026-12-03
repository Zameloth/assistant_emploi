import { createMemoryHistory } from "@tanstack/react-router";
import { ecouterNavigationDuServiceWorker } from "@/lib/messages-sw";
import { createAppRouter } from "@/router";

function installer() {
  const conteneur = new EventTarget();
  const router = createAppRouter(createMemoryHistory({ initialEntries: ["/tri"] }));
  ecouterNavigationDuServiceWorker(router, conteneur);
  const envoyer = (data: unknown) => conteneur.dispatchEvent(new MessageEvent("message", { data }));
  return { router, envoyer };
}

describe("navigation demandée par le service worker", () => {
  it("mène le routeur à la route profonde du message", async () => {
    const { router, envoyer } = installer();
    await router.load();

    envoyer({ type: "naviguer", url: "/offres/12" });
    await router.load();

    expect(router.state.location.pathname).toBe("/offres/12");
  });

  it("ignore un message étranger ou une URL qui sort de l'application", async () => {
    const { router, envoyer } = installer();
    await router.load();

    envoyer({ type: "autre", url: "/offres/12" });
    envoyer({ type: "naviguer", url: "https://evil.example/x" });
    await router.load();

    expect(router.state.location.pathname).toBe("/tri");
  });
});
