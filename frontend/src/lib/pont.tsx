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
import type { components } from "@/api/schema";
import { useNavigateur } from "@/lib/navigateur";

/* Le pont avec l'extension navigateur (#125), quand la SPA s'affiche dans son panneau latéral. Les
 * messages sont ceux de `extension/src/pont.ts` : à changer ensemble. */

/** Ce que l'extension a lu d'un onglet, tel que l'app l'attend. */
type Lecture = components["schemas"]["PageDeLExtension"];
type Instantane = {
  cadres: components["schemas"]["CadreEnregistre"][];
  repli: string | null;
  cadres_ignores: string[];
};

type MessageDeLaSpa =
  | { type: "pret" }
  | { type: "ouvrir"; dossier: string; url: string }
  | { type: "fermer"; dossier: string }
  | { type: "lire"; dossier: string }
  | { type: "enregistrer"; dossier: string };

type MessageDuPanneau =
  | { type: "onglet"; dossier: string | null }
  | { type: "ouverture"; dossier: string; erreur: string | null }
  | { type: "lecture"; dossier: string; erreur: string | null; lecture: Lecture | null }
  | { type: "instantane"; dossier: string; erreur: string | null; instantane: Instantane | null };

type Reponse = Exclude<MessageDuPanneau, { type: "onglet" }>;

/** Au-delà, l'extension ne répondra pas : la page est bloquée, ou l'extension, qui se met à jour à
 * part de l'app, ne connaît pas encore le geste. */
const DELAI_DE_REPONSE = 15_000;

export type Pont = {
  /** Ouvre l'Offre dans l'onglet de la Candidature, ou le remet devant ; rejette avec la raison
   * d'un refus. */
  ouvrir(dossier: string, url: string): Promise<void>;
  /** Ferme l'onglet de la Candidature, envoyée ou abandonnée ; sans effet s'il n'y en a pas. */
  fermer(dossier: string): void;
  /** Lit l'onglet de la Candidature, à défaut l'onglet actif ; rejette avec la raison d'un
   * échec. */
  lire(dossier: string): Promise<Lecture>;
  /** Le DOM de chaque cadre du même onglet. */
  enregistrer(dossier: string): Promise<Instantane>;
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
  /** Les gestes qui attendent leur réponse, par type de réponse et Candidature. */
  const attentes = useRef(new Map<string, (reponse: Reponse) => void>());

  useEffect(() => {
    if (!encadree || !origines?.length) return;
    const recevoir = (evenement: MessageEvent) => {
      if (evenement.source !== window.parent || !origines.includes(evenement.origin)) return;
      setOrigine(evenement.origin);
      const message = evenement.data as MessageDuPanneau;
      if (message.type !== "onglet") {
        attentes.current.get(`${message.type}:${message.dossier}`)?.(message);
      } else if (message.dossier !== null) {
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

  const pont = useMemo<Pont | null>(() => {
    if (origine === null) return null;
    /** Envoie le geste et attend sa réponse `type` ; rejette avec son erreur, ou sans réponse. */
    const demander = <T extends Reponse["type"]>(
      message: MessageDeLaSpa & { dossier: string },
      type: T,
    ) =>
      new Promise<Extract<Reponse, { type: T }>>((resolve, reject) => {
        const cle = `${type}:${message.dossier}`;
        const finir = () => {
          clearTimeout(delai);
          attentes.current.delete(cle);
        };
        const delai = setTimeout(() => {
          finir();
          reject(
            new Error(
              "L'extension ne répond pas : rechargez la page, ou mettez l'extension à jour.",
            ),
          );
        }, DELAI_DE_REPONSE);
        attentes.current.set(cle, (reponse) => {
          finir();
          if (reponse.erreur !== null) reject(new Error(reponse.erreur));
          else resolve(reponse as Extract<Reponse, { type: T }>);
        });
        envoyer(message, origine);
      });
    return {
      ouvrir: async (dossier, url) => {
        await demander({ type: "ouvrir", dossier, url }, "ouverture");
      },
      fermer: (dossier) => envoyer({ type: "fermer", dossier }, origine),
      lire: async (dossier) => (await demander({ type: "lire", dossier }, "lecture")).lecture!,
      enregistrer: async (dossier) =>
        (await demander({ type: "enregistrer", dossier }, "instantane")).instantane!,
    };
  }, [origine]);
  return <Contexte value={pont}>{children}</Contexte>;
}
