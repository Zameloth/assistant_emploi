/// Service worker (injectManifest) : push et clic sur notification, page de repli hors ligne.
/// Aucun cache de données : seule la page de repli est précachée.
import { notificationDuPush, clicSurNotification, type ClientFenetre } from "@/sw-logic";

// Le projet type le DOM, pas WebWorker : on ne déclare que ce que ce fichier utilise.
interface EvenementAttente extends Event {
  waitUntil(promesse: Promise<unknown>): void;
}
interface ContexteWorker {
  __WB_MANIFEST: { url: string; revision: string | null }[];
  registration: { showNotification(titre: string, options?: object): Promise<void> };
  clients: {
    matchAll(options: object): Promise<ClientFenetre[]>;
    openWindow(url: string): Promise<unknown>;
    claim(): Promise<void>;
  };
  skipWaiting(): Promise<void>;
  addEventListener(type: string, ecouteur: (evenement: never) => void): void;
}
declare const self: ContexteWorker;

const CACHE = "hors-ligne-v1";
const PAGE_DE_REPLI = "/offline.html";

self.addEventListener("install", (evenement: EvenementAttente) => {
  const urls = self.__WB_MANIFEST.map((entree) => entree.url);
  evenement.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(urls))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (evenement: EvenementAttente) => {
  evenement.waitUntil(
    caches
      .keys()
      .then((noms) =>
        Promise.all(noms.filter((nom) => nom !== CACHE).map((nom) => caches.delete(nom))),
      )
      .then(() => self.clients.claim()),
  );
});

// Hors ligne, une navigation affiche la page de repli ; tout le reste passe par le réseau.
self.addEventListener(
  "fetch",
  (evenement: Event & { request: Request; respondWith(r: Promise<Response>): void }) => {
    if (evenement.request.mode !== "navigate") return;
    evenement.respondWith(
      fetch(evenement.request).catch(
        async () => (await caches.match(PAGE_DE_REPLI)) ?? Response.error(),
      ),
    );
  },
);

self.addEventListener(
  "push",
  (evenement: EvenementAttente & { data: { text(): string } | null }) => {
    const { titre, options } = notificationDuPush(evenement.data?.text() ?? null);
    evenement.waitUntil(self.registration.showNotification(titre, options));
  },
);

self.addEventListener(
  "notificationclick",
  (evenement: EvenementAttente & { notification: { close(): void; data?: { url?: string } } }) => {
    evenement.notification.close();
    const url = evenement.notification.data?.url ?? "/";
    evenement.waitUntil(
      self.clients
        .matchAll({ type: "window" })
        .then((fenetres) =>
          clicSurNotification(url, fenetres, (cible) => self.clients.openWindow(cible)),
        ),
    );
  },
);
