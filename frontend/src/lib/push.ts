import { api } from "@/api/client";

export type EtatPush = "non-supporte" | "refuse" | "inactif" | "actif";

export function pushSupporte(): boolean {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

async function registration() {
  return (await navigator.serviceWorker.ready) as ServiceWorkerRegistration;
}

export async function etatPush(): Promise<EtatPush> {
  if (!pushSupporte()) return "non-supporte";
  if (Notification.permission === "denied") return "refuse";
  const souscription = await (await registration()).pushManager.getSubscription();
  return souscription ? "actif" : "inactif";
}

/** `applicationServerKey` attend les octets de la clé publique VAPID, servie en base64url. */
function cleEnOctets(cle: string): Uint8Array<ArrayBuffer> {
  const base64 = cle
    .replace(/-/g, "+")
    .replace(/_/g, "/")
    .padEnd(Math.ceil(cle.length / 4) * 4, "=");
  return Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
}

function libelleAppareil(): string {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return "Android";
  if (/Macintosh/.test(ua)) return "Mac";
  return "Navigateur";
}

/** À appeler depuis un geste de l'utilisateur : iOS refuse la demande de permission sinon. */
export async function activerPush(): Promise<EtatPush> {
  if ((await Notification.requestPermission()) !== "granted") return "refuse";
  const { data } = await api.GET("/api/push/cle-publique");
  if (!data) throw new Error("Clé publique VAPID indisponible");
  const souscription = await (
    await registration()
  ).pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: cleEnOctets(data.cle),
  });
  const { endpoint, keys } = souscription.toJSON() as {
    endpoint: string;
    keys: { p256dh: string; auth: string };
  };
  const { error } = await api.POST("/api/push/abonnements", {
    body: { endpoint, keys, libelle: libelleAppareil() },
  });
  if (error) throw new Error("Abonnement refusé par le serveur");
  return "actif";
}

export async function envoyerNotificationDeTest(): Promise<{
  envoyees: number;
  purgees: number;
  echecs: number;
}> {
  const { data } = await api.POST("/api/push/test");
  if (!data) throw new Error("Envoi de la notification de test impossible");
  return data;
}

export async function desactiverPush(): Promise<void> {
  const souscription = await (await registration()).pushManager.getSubscription();
  if (!souscription) return;
  const { endpoint } = souscription;
  await souscription.unsubscribe();
  const { error } = await api.DELETE("/api/push/abonnements", { body: { endpoint } });
  if (error) throw new Error("Désabonnement non enregistré par le serveur");
}
