import { browser } from "wxt/browser";
import { lireAdresseApp } from "../../src/adresse-app";
import { prendreLecture, surDemandeDeLecture } from "../../src/lecture-demandee";
import { enregistrerPage, lireOffre, lirePage } from "../../src/lecture";
import {
  adresseDeLOngletActif,
  candidatureDeLOngletActif,
  fermerOnglet,
  ongletActifSur,
  ongletALire,
  ouvrirOnglet,
} from "../../src/onglets";
import { origineDeLExtension } from "../../src/origine-extension";
import { inventorier, marquer, remplir } from "../../src/remplissage";
import { lireMessage, type MessageDeLaSpa, type MessageDuPanneau } from "../../src/pont";

/** Au-delà, une app affichée qui ne s'est pas manifestée ne reconnaît pas l'extension. */
const DELAI_DU_PONT = 10_000;

const etat = document.querySelector<HTMLElement>("[role=status]")!;
const contenu = document.querySelector("main")!;

let app: { origine: string; cadre: HTMLIFrameElement } | null = null;
/** La SPA affichée écoute. */
let prete = false;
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

async function direLaPage() {
  envoyer({ type: "page", url: await adresseDeLOngletActif() });
}

async function direLOnglet() {
  await direLaPage();
  envoyer({ type: "onglet", dossier: await candidatureDeLOngletActif() });
}

/** Passe à la SPA le « Lire cette Offre » du clic droit ; tant qu'elle n'écoute pas, il attend. */
async function transmettreLaDemande() {
  if (!prete) return;
  const url = await prendreLecture((await browser.windows.getCurrent()).id);
  if (url === null) return;
  await direLaPage();
  envoyer({ type: "lecture_demandee", url });
}

/** Le résultat d'un geste, ou l'erreur à montrer. */
async function essayer<T>(geste: Promise<T>): Promise<[T | null, string | null]> {
  try {
    return [await geste, null];
  } catch (e) {
    return [null, e instanceof Error ? e.message : String(e)];
  }
}

async function ouvrir(dossier: string, url: string) {
  const [, erreur] = await essayer(ouvrirOnglet(dossier, url));
  envoyer({ type: "ouverture", dossier, erreur });
  await direLOnglet();
}

/** L'onglet se choisit dans la file, après les ouvertures demandées ; la page se lit hors d'elle :
 * une page qui ne répond pas ne bloque pas les gestes suivants. */
function surLOnglet<O, T>(
  choisir: () => Promise<O>,
  geste: (onglet: O) => Promise<T>,
  repondre: (resultat: T | null, erreur: string | null) => MessageDuPanneau,
) {
  enFile(async () => {
    const [onglet, erreur] = await essayer(choisir());
    if (onglet === null) return envoyer(repondre(null, erreur));
    void essayer(geste(onglet)).then((fini) => envoyer(repondre(...fini)));
  });
}

function traiter(message: MessageDeLaSpa) {
  switch (message.type) {
    case "pret":
      clearTimeout(attente);
      etat.textContent = "";
      prete = true;
      enFile(direLOnglet);
      return enFile(transmettreLaDemande);
    case "ouvrir":
      return enFile(() => ouvrir(message.dossier, message.url));
    case "fermer":
      return enFile(() => fermerOnglet(message.dossier));
    case "lire":
      return surLOnglet(
        () => ongletALire(message.dossier),
        lirePage,
        (lecture, erreur) => ({ type: "lecture", dossier: message.dossier, erreur, lecture }),
      );
    case "enregistrer":
      return surLOnglet(
        () => ongletALire(message.dossier),
        enregistrerPage,
        (instantane, erreur) => ({
          type: "instantane",
          dossier: message.dossier,
          erreur,
          instantane,
        }),
      );
    case "inventorier":
      return surLOnglet(
        () => ongletALire(message.dossier, "rempli"),
        (onglet) => inventorier(message.dossier, onglet),
        (inventaire, erreur) => ({
          type: "inventaire",
          dossier: message.dossier,
          erreur,
          inventaire,
        }),
      );
    case "remplir":
      return void essayer(remplir(message.dossier, message.plan)).then(([champs, erreur]) =>
        envoyer({ type: "remplissage", dossier: message.dossier, erreur, champs }),
      );
    case "marquer":
      // Les contours en moins ne changent rien au formulaire rempli, ni au bilan de l'app.
      return void marquer(message.dossier, message.etats).catch((e: unknown) => console.error(e));
    case "lire_offre":
      return surLOnglet(
        () => ongletActifSur(message.url),
        lireOffre,
        (offre, erreur) => ({ type: "offre_lue", url: message.url, erreur, offre }),
      );
  }
}

async function afficher() {
  const origine = await lireAdresseApp();
  prete = false;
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

// L'onglet affiché navigue, parfois sans recharger (les Offres de LinkedIn) : seule l'adresse est
// redite, l'écran de la Candidature en cours reste.
browser.tabs.onUpdated.addListener((_, { url }, onglet) => {
  if (url === undefined || !onglet.active) return;
  enFile(async () => {
    if (onglet.windowId === (await browser.windows.getCurrent()).id) await direLaPage();
  });
});

surDemandeDeLecture(() => enFile(transmettreLaDemande));

browser.storage.local.onChanged.addListener(() => void afficher());

void afficher();
