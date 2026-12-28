import { browser } from "wxt/browser";
import { lireAdresseApp } from "../../src/adresse-app";
import { candidatureDeLOngletActif, fermerOnglet, ouvrirOnglet } from "../../src/onglets";
import { origineDeLExtension } from "../../src/origine-extension";
import { lireMessage, type MessageDeLaSpa, type MessageDuPanneau } from "../../src/pont";

/** Au-delà, une app affichée qui ne s'est pas manifestée ne reconnaît pas l'extension. */
const DELAI_DU_PONT = 10_000;

const etat = document.querySelector<HTMLElement>("[role=status]")!;
const contenu = document.querySelector("main")!;

let app: { origine: string; cadre: HTMLIFrameElement } | null = null;
let attente: ReturnType<typeof setTimeout> | undefined;

function envoyer(message: MessageDuPanneau) {
  app?.cadre.contentWindow?.postMessage(message, app.origine);
}

/** Les gestes sur les onglets, un par un et dans l'ordre : deux « Ouvrir » de suite ne font qu'un
 * onglet, et la SPA apprend en dernier la Candidature de l'onglet affiché. */
let gestesEnCours: Promise<void> = Promise.resolve();
function enFile(geste: () => Promise<void>) {
  gestesEnCours = gestesEnCours.then(geste).catch((erreur: unknown) => console.error(erreur));
}

async function direLOnglet() {
  envoyer({ type: "onglet", dossier: await candidatureDeLOngletActif() });
}

async function ouvrir(dossier: string, url: string) {
  let erreur: string | null = null;
  try {
    await ouvrirOnglet(dossier, url);
  } catch (e) {
    erreur = e instanceof Error ? e.message : String(e);
  }
  envoyer({ type: "ouverture", dossier, erreur });
  await direLOnglet();
}

function traiter(message: MessageDeLaSpa) {
  switch (message.type) {
    case "pret":
      clearTimeout(attente);
      etat.textContent = "";
      return enFile(direLOnglet);
    case "ouvrir":
      return enFile(() => ouvrir(message.dossier, message.url));
    case "fermer":
      return enFile(() => fermerOnglet(message.dossier));
  }
}

async function afficher() {
  const origine = await lireAdresseApp();
  clearTimeout(attente);
  if (origine === null) {
    app = null;
    etat.textContent = "L'adresse de l'app n'est pas réglée.";
    const bouton = document.createElement("button");
    bouton.type = "button";
    bouton.textContent = "Ouvrir les réglages";
    bouton.addEventListener("click", () => void browser.runtime.openOptionsPage());
    contenu.replaceChildren(bouton);
    return;
  }
  etat.textContent = "";
  const cadre = document.createElement("iframe");
  cadre.title = "Assistant emploi";
  cadre.allow = "clipboard-write";
  cadre.src = `${origine}/candidatures`;
  attente = setTimeout(() => {
    etat.textContent = `L'app ne répond pas au panneau : elle est injoignable, ou ORIGINES_EXTENSION, dans sa configuration, ne contient pas ${origineDeLExtension()}.`;
  }, DELAI_DU_PONT);
  app = { origine, cadre };
  contenu.replaceChildren(cadre);
}

window.addEventListener("message", (evenement) => {
  if (app === null) return;
  const message = lireMessage(evenement, app.origine, app.cadre.contentWindow);
  if (message !== null) traiter(message);
});

// Un panneau par fenêtre : il ne suit que les onglets de la sienne.
browser.tabs.onActivated.addListener(({ windowId }) =>
  enFile(async () => {
    if (windowId === (await browser.windows.getCurrent()).id) await direLOnglet();
  }),
);

browser.storage.local.onChanged.addListener(() => void afficher());

void afficher();
