import { browser } from "wxt/browser";
import { enregistrerAdresseApp, lireAdresseApp } from "../../src/adresse-app";
import { MOTIFS_LISTE_BLANCHE } from "../../src/liste-blanche";
import { origineDeLExtension } from "../../src/origine-extension";

const formulaire = document.querySelector<HTMLFormElement>("form")!;
const champ = document.querySelector<HTMLInputElement>("#adresse-app")!;
const etat = document.querySelector<HTMLElement>("[role=status]")!;

document.querySelector("#origine-extension")!.textContent = origineDeLExtension();

formulaire.addEventListener("submit", async (evenement) => {
  evenement.preventDefault();
  const origine = await enregistrerAdresseApp(champ.value);
  if (origine === null) {
    etat.textContent = "Adresse refusée : il faut une adresse https, comme https://….ts.net.";
    return;
  }
  champ.value = origine;
  etat.textContent = "Adresse enregistrée.";
});

document.querySelector("#autoriser")!.addEventListener("click", async () => {
  // Dans le geste : rien d'asynchrone avant la demande.
  const accord = await browser.permissions.request({ origins: MOTIFS_LISTE_BLANCHE });
  etat.textContent = accord ? "Lecture autorisée." : "Lecture non autorisée.";
});

void lireAdresseApp().then((adresse) => {
  // La lecture est asynchrone : ne pas écraser ce que l'utilisateur a déjà tapé.
  if (adresse !== null && champ.value === "") champ.value = adresse;
});
