import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { QUERY_PC } from "@/components/onglets";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

export type Geste = "ecarter" | "plus_tard" | "postuler";
type Verdict = NonNullable<components["schemas"]["AdequationAffichee"]["verdict"]>;
export type MotifNoGo = NonNullable<components["schemas"]["MotifPasInteresse"]["motif"]>;

/** Le motif facultatif d'un « Pas intéressé » : un Critère éliminatoire, et/ou une note. */
export type Motif = { motif?: MotifNoGo; note?: string };

/** Ce qu'un geste doit savoir de l'Offre. */
export type OffreDuGeste = { id: number; entreprise: string };

export const LIBELLES_GESTES: Record<Geste, string> = {
  ecarter: "Pas intéressé",
  plus_tard: "Je vois plus tard",
  postuler: "Je postule",
};

export const LIBELLES_MOTIFS: Record<MotifNoGo, string> = {
  contrat: "Contrat",
  lieu: "Lieu",
  experience: "Expérience",
  titre: "Intitulé",
  autre: "Autre",
};

/** Les choix rapides : les Critères éliminatoires d'`attentes.yaml`. */
const CRITERES_ELIMINATOIRES = ["contrat", "lieu", "experience", "titre"] as const;

/** Le toast « Annuler » retient l'écriture pendant ce délai. */
export const DELAI_ANNULATION_MS = 5000;

export type GesteEnAttente<O extends OffreDuGeste = OffreDuGeste, G extends string = Geste> = {
  offre: O;
  geste: G;
  motif?: Motif;
};

/** Le message d'erreur d'une réponse de l'API, ou « Échec (statut) ». */
export function detail(error: unknown, statut: number): string {
  const d = (error as { detail?: unknown } | undefined)?.detail;
  return typeof d === "string" ? d : `Échec (${statut})`;
}

/** Écrit le geste : « Je postule » passe par la création de la Candidature (`POST
 * /candidatures`), qui écrit aussi le Label go ; « Pas intéressé » écrit le Label no-go. */
export async function ecrireGeste({ offre, geste, motif }: GesteEnAttente): Promise<void> {
  const path = { offre_id: offre.id };
  const { error, response } =
    geste === "postuler"
      ? await api.POST("/api/candidatures", {
          // Les champs d'une Offre créée à la main sont ignorés quand l'Offre est connue.
          body: { offre_id: offre.id, entreprise: "", titre: "", ville: "" },
        })
      : geste === "ecarter"
        ? await api.POST("/api/offres/{offre_id}/ecarter", { params: { path }, body: motif ?? {} })
        : await api.POST("/api/offres/{offre_id}/plus-tard", { params: { path } });
  if (!response.ok) throw new Error(detail(error, response.status));
}

/**
 * Un geste à la fois reste annulable pendant `DELAI_ANNULATION_MS` ; un nouveau geste écrit
 * aussitôt le précédent, et quitter la page aussi. `suspendre` retire le geste sans l'écrire,
 * le temps de saisir un motif : `lancer` le reprend.
 */
export function useGestesDifferes<O extends OffreDuGeste, G extends string = Geste>({
  ecrire: ecritureDuGeste,
  onEcrit,
  onEchec,
}: {
  /** Écrit le geste : `ecrireGeste` pour le Tri, l'écriture du Label pour l'onglet Labels. */
  ecrire: (attente: GesteEnAttente<O, G>) => Promise<void>;
  onEcrit?: (attente: GesteEnAttente<O, G>) => void;
  onEchec?: (attente: GesteEnAttente<O, G>, erreur: Error) => void;
}) {
  const [enAttente, setEnAttente] = useState<GesteEnAttente<O, G> | null>(null);
  const courant = useRef<{
    attente: GesteEnAttente<O, G>;
    minuteur: ReturnType<typeof setTimeout>;
  } | null>(null);
  const rappels = useRef({ ecritureDuGeste, onEcrit, onEchec });
  rappels.current = { ecritureDuGeste, onEcrit, onEchec };

  const retirer = useCallback(() => {
    const c = courant.current;
    if (!c) return null;
    clearTimeout(c.minuteur);
    courant.current = null;
    setEnAttente(null);
    return c.attente;
  }, []);

  const ecrire = useCallback(() => {
    const attente = retirer();
    if (!attente) return;
    rappels.current.ecritureDuGeste(attente).then(
      () => rappels.current.onEcrit?.(attente),
      (erreur: Error) => rappels.current.onEchec?.(attente, erreur),
    );
  }, [retirer]);

  const lancer = useCallback(
    (attente: GesteEnAttente<O, G>) => {
      ecrire();
      courant.current = { attente, minuteur: setTimeout(ecrire, DELAI_ANNULATION_MS) };
      setEnAttente(attente);
    },
    [ecrire],
  );

  useEffect(() => ecrire, [ecrire]);

  return { enAttente, lancer, annuler: retirer, suspendre: retirer };
}

export function ToastAnnuler({
  attente,
  onAnnuler,
  onAjouterMotif,
  libelles = LIBELLES_GESTES,
  gesteSansMotif = "ecarter",
}: {
  attente: GesteEnAttente<OffreDuGeste, string> | null;
  onAnnuler: () => void;
  onAjouterMotif: () => void;
  /** Le libellé de chaque geste ; ceux du Tri par défaut. */
  libelles?: Record<string, string>;
  /** Le ou les gestes auxquels on peut encore ajouter un motif (« écarter » au Tri, « no_go »
   * aux Labels). */
  gesteSansMotif?: string | readonly string[];
}) {
  const surPc = useMediaQuery(QUERY_PC);
  if (!attente) return null;
  const sansMotif = [gesteSansMotif].flat().includes(attente.geste) && !attente.motif;
  return (
    <div
      role="status"
      className={cn(
        "fixed z-10 flex gap-3 rounded-lg bg-foreground px-4 py-3 text-sm text-background shadow-lg",
        // Sur téléphone, au-dessus de la barre d'onglets. Sur PC, dans le bas de la barre d'onglets
        // (`w-56`, `p-3`) : une zone vide, hors des boutons de gestes de la carte et de la fiche.
        surPc
          ? "bottom-3 left-3 w-50 flex-col items-start"
          : "inset-x-4 bottom-24 mx-auto max-w-md items-center justify-between",
      )}
    >
      <span>
        {libelles[attente.geste]} · {attente.offre.entreprise}
      </span>
      <span className="flex gap-3">
        {sansMotif && (
          <button type="button" className="underline" onClick={onAjouterMotif}>
            Ajouter un motif
          </button>
        )}
        <button type="button" className="font-semibold underline" onClick={onAnnuler}>
          Annuler
        </button>
      </span>
    </div>
  );
}

/** Écarter une Offre que l'assistant conseillait (Verdict « postuler ») demande un motif. */
export const demandeUnMotif = (verdict: Verdict | null, geste: Geste) =>
  geste === "ecarter" && verdict === "postuler";

const BOUTON_GESTE =
  "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50";
const TOUCHES: Record<Geste, string> = { ecarter: "X", plus_tard: "L", postuler: "P" };

/** Les boutons des gestes, dans l'ordre du swipe : gauche, plus tard, droite. */
export function BoutonsGestes({
  gestes = ["ecarter", "plus_tard", "postuler"],
  onGeste,
  avecRaccourcis = false,
  desactives = false,
}: {
  gestes?: readonly Geste[];
  onGeste: (geste: Geste) => void;
  avecRaccourcis?: boolean;
  desactives?: boolean;
}) {
  return (
    <div className="flex gap-2">
      {gestes.map((geste) => (
        <button
          key={geste}
          type="button"
          disabled={desactives}
          className={cn(BOUTON_GESTE, geste === "postuler" && "bg-primary text-primary-foreground")}
          aria-keyshortcuts={avecRaccourcis ? TOUCHES[geste] : undefined}
          onClick={() => onGeste(geste)}
        >
          {LIBELLES_GESTES[geste]}
        </button>
      ))}
    </div>
  );
}

const BOUTON_DIALOGUE = "flex-1 rounded-md border border-border px-3 py-2 text-sm";

export function DialogueMotif({
  offre,
  conseillee,
  onEcarter,
  onRetour,
  titre = `Un motif pour écarter ${offre.entreprise} ?`,
  validation = "Écarter",
}: {
  offre: OffreDuGeste;
  /** L'assistant conseillait de postuler. */
  conseillee: boolean;
  onEcarter: (motif: Motif | undefined) => void;
  onRetour: () => void;
  titre?: string;
  validation?: string;
}) {
  const [critere, setCritere] = useState<MotifNoGo | null>(null);
  const [note, setNote] = useState("");
  const valider = () => {
    const motif: Motif = {};
    if (critere) motif.motif = critere;
    if (note.trim()) motif.note = note.trim();
    onEcarter(Object.keys(motif).length ? motif : undefined);
  };
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/40 p-4 sm:items-center">
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="titre-motif"
        className="flex w-full max-w-md flex-col gap-3 rounded-xl bg-background p-4"
        onSubmit={(e) => {
          e.preventDefault();
          valider();
        }}
      >
        <h2 id="titre-motif" className="font-semibold">
          {titre}
        </h2>
        {conseillee && (
          <p className="text-sm text-muted-foreground">L'assistant conseillait de postuler.</p>
        )}
        <fieldset className="flex flex-wrap gap-2">
          <legend className="mb-1 text-sm">Critère éliminatoire (facultatif)</legend>
          {CRITERES_ELIMINATOIRES.map((c) => (
            <label
              key={c}
              className={cn(
                "cursor-pointer rounded-full border border-border px-3 py-1 text-sm",
                critere === c && "bg-primary text-primary-foreground",
              )}
            >
              <input
                type="radio"
                name="critere"
                value={c}
                checked={critere === c}
                onChange={() => setCritere(c)}
                onClick={() => critere === c && setCritere(null)}
                className="sr-only"
              />
              {LIBELLES_MOTIFS[c]}
            </label>
          ))}
        </fieldset>
        <label className="flex flex-col gap-1 text-sm">
          Précision (facultatif)
          <textarea
            // Le dialogue s'ouvre pour cette saisie.
            autoFocus
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="rounded-md border border-border p-2"
          />
        </label>
        <div className="flex gap-2">
          <button type="button" className={BOUTON_DIALOGUE} onClick={onRetour}>
            Retour
          </button>
          <button type="submit" className={`${BOUTON_DIALOGUE} bg-primary text-primary-foreground`}>
            {validation}
          </button>
        </div>
      </form>
    </div>
  );
}
