import { useRouter } from "@tanstack/react-router";
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useNavigateur } from "@/lib/navigateur";

/* Le pont avec l'extension navigateur (#125), quand la SPA s'affiche dans son panneau latéral. Les
 * messages sont ceux de `extension/src/pont.ts` : à changer ensemble. */

type MessageDeLaSpa =
  | { type: "pret" }
  | { type: "ouvrir"; dossier: string; url: string }
  | { type: "fermer"; dossier: string };

type MessageDuPanneau =
  | { type: "onglet"; dossier: string | null }
  | { type: "ouverture"; dossier: string; erreur: string | null };

export type Pont = {
  /** Ouvre l'Offre dans l'onglet de la Candidature, ou le remet devant ; rejette avec la raison
   * d'un refus. */
  ouvrir(dossier: string, url: string): Promise<void>;
  /** Ferme l'onglet de la Candidature, envoyée ou abandonnée ; sans effet s'il n'y en a pas. */
  fermer(dossier: string): void;
};

const Contexte = createContext<Pont | null>(null);

/** Le pont, ou `null` hors du panneau de l'extension. */
export const usePont = () => useContext(Contexte);

const envoyer = (message: MessageDeLaSpa, origine: string) =>
  window.parent.postMessage(message, origine);

/** Se présente au panneau, et suit la Candidature de l'onglet affiché. La SPA ne parle qu'aux
 * origines configurées dans l'app, et n'écoute qu'elles : une autre page qui l'afficherait dans un
 * cadre n'obtient rien. */
export function AvecPont({ children }: { children: ReactNode }) {
  const encadree = window.parent !== window;
  const origines = useNavigateur(encadree).data?.origines_extension;
  const router = useRouter();
  /** L'origine du panneau, connue à son premier message. */
  const [origine, setOrigine] = useState<string | null>(null);
  const ouvertures = useRef(new Map<string, (erreur: string | null) => void>());

  useEffect(() => {
    if (!encadree || !origines?.length) return;
    const recevoir = (evenement: MessageEvent) => {
      if (evenement.source !== window.parent || !origines.includes(evenement.origin)) return;
      setOrigine(evenement.origin);
      const message = evenement.data as MessageDuPanneau;
      if (message.type === "ouverture") {
        ouvertures.current.get(message.dossier)?.(message.erreur);
        ouvertures.current.delete(message.dossier);
      } else if (message.type === "onglet" && message.dossier !== null) {
        const affiche = (router.state.location.search as { dossier?: string }).dossier;
        // Déjà affichée : ne pas quitter la vue en cours (Relecture, formulaire).
        if (affiche === message.dossier) return;
        void router.navigate({
          to: "/candidatures",
          search: { dossier: message.dossier, vue: "envoi" },
        });
      }
    };
    window.addEventListener("message", recevoir);
    for (const o of origines) envoyer({ type: "pret" }, o);
    return () => window.removeEventListener("message", recevoir);
  }, [encadree, origines, router]);

  const pont = useMemo<Pont | null>(
    () =>
      origine === null
        ? null
        : {
            ouvrir: (dossier, url) =>
              new Promise((resolve, reject) => {
                ouvertures.current.set(dossier, (erreur) =>
                  erreur === null ? resolve() : reject(new Error(erreur)),
                );
                envoyer({ type: "ouvrir", dossier, url }, origine);
              }),
            fermer: (dossier) => envoyer({ type: "fermer", dossier }, origine),
          },
    [origine],
  );
  return <Contexte value={pont}>{children}</Contexte>;
}
