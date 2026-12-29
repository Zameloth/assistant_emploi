/** « Lire cette Offre » au clic droit dans la page : l'arrière-plan dépose la demande, le panneau de
 * la même fenêtre la prend quand l'app y est prête. Elle passe par `storage.session` et non par un
 * message : le clic peut ouvrir le panneau, qui n'écoute pas encore. */
import { browser } from "wxt/browser";

const CLE = "lecture-demandee";
/** Au-delà, le geste est oublié : une app longtemps injoignable ne lit pas une page à son retour. */
const VALIDITE = 60_000;

type Demande = { url: string; fenetre: number; le: number };

export async function demanderLecture(url: string, fenetre: number): Promise<void> {
  const demande: Demande = { url, fenetre, le: Date.now() };
  await browser.storage.session.set({ [CLE]: demande });
}

/** L'adresse de la page à lire dans cette fenêtre, une seule fois ; `null` sans demande récente. */
export async function prendreLecture(fenetre: number | undefined): Promise<string | null> {
  const demande = (await browser.storage.session.get<Record<string, Demande | undefined>>(CLE))[
    CLE
  ];
  if (demande === undefined || demande.fenetre !== fenetre) return null;
  await browser.storage.session.remove(CLE);
  return Date.now() - demande.le < VALIDITE ? demande.url : null;
}

export function surDemandeDeLecture(prevenir: () => void): void {
  browser.storage.session.onChanged.addListener((changements) => {
    if (changements[CLE]?.newValue !== undefined) prevenir();
  });
}
