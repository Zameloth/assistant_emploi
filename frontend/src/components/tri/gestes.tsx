import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { Offre } from "@/components/tri/adequation";

export type Geste = "ecarter" | "plus_tard" | "postuler";

export const LIBELLES_GESTES: Record<Geste, string> = {
  ecarter: "Pas intéressé",
  plus_tard: "Je vois plus tard",
  postuler: "Je postule",
};

/** Le toast « Annuler » retient l'écriture pendant ce délai. */
export const DELAI_ANNULATION_MS = 5000;

export type GesteEnAttente = { offre: Offre; geste: Geste; motif?: string };

function detail(error: unknown, statut: number): string {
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
        ? await api.POST("/api/offres/{offre_id}/ecarter", {
            params: { path },
            body: motif ? { motif } : {},
          })
        : await api.POST("/api/offres/{offre_id}/plus-tard", { params: { path } });
  if (!response.ok) throw new Error(detail(error, response.status));
}

/**
 * Un geste à la fois reste annulable pendant `DELAI_ANNULATION_MS` ; un nouveau geste écrit
 * aussitôt le précédent, et quitter la page aussi.
 */
export function useGestesDifferes({
  onEcrit,
  onEchec,
}: {
  onEcrit?: (attente: GesteEnAttente) => void;
  onEchec?: (attente: GesteEnAttente, erreur: Error) => void;
}) {
  const [enAttente, setEnAttente] = useState<GesteEnAttente | null>(null);
  const courant = useRef<{ attente: GesteEnAttente; minuteur: ReturnType<typeof setTimeout> } | null>(
    null,
  );
  const rappels = useRef({ onEcrit, onEchec });
  rappels.current = { onEcrit, onEchec };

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
    ecrireGeste(attente).then(
      () => rappels.current.onEcrit?.(attente),
      (erreur: Error) => rappels.current.onEchec?.(attente, erreur),
    );
  }, [retirer]);

  const lancer = useCallback(
    (attente: GesteEnAttente) => {
      ecrire();
      courant.current = { attente, minuteur: setTimeout(ecrire, DELAI_ANNULATION_MS) };
      setEnAttente(attente);
    },
    [ecrire],
  );

  useEffect(() => ecrire, [ecrire]);

  return { enAttente, lancer, annuler: retirer };
}

export function ToastAnnuler({
  attente,
  onAnnuler,
}: {
  attente: GesteEnAttente | null;
  onAnnuler: () => void;
}) {
  if (!attente) return null;
  return (
    <div
      role="status"
      className="fixed inset-x-4 bottom-24 z-10 mx-auto flex max-w-md items-center justify-between gap-3 rounded-lg bg-foreground px-4 py-3 text-sm text-background shadow-lg"
    >
      <span>
        {LIBELLES_GESTES[attente.geste]} · {attente.offre.entreprise}
      </span>
      <button type="button" className="font-semibold underline" onClick={onAnnuler}>
        Annuler
      </button>
    </div>
  );
}

/** Écarter une Offre que l'assistant conseillait (Verdict « postuler ») demande un motif. */
export const demandeUnMotif = (offre: Offre, geste: Geste) =>
  geste === "ecarter" && offre.adequation.verdict === "postuler";

export function DialogueMotif({
  offre,
  onEcarter,
  onRetour,
}: {
  offre: Offre;
  onEcarter: (motif: string) => void;
  onRetour: () => void;
}) {
  const [motif, setMotif] = useState("");
  return (
    <div className="fixed inset-0 z-20 flex items-end justify-center bg-black/40 p-4 sm:items-center">
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="titre-motif"
        className="flex w-full max-w-md flex-col gap-3 rounded-xl bg-background p-4"
        onSubmit={(e) => {
          e.preventDefault();
          onEcarter(motif.trim());
        }}
      >
        <h2 id="titre-motif" className="font-semibold">
          Un motif pour écarter {offre.entreprise} ?
        </h2>
        <p className="text-sm text-muted-foreground">L'assistant conseillait de postuler.</p>
        <label className="flex flex-col gap-1 text-sm">
          Motif (facultatif)
          <textarea
            autoFocus
            value={motif}
            onChange={(e) => setMotif(e.target.value)}
            className="rounded-md border border-border p-2"
          />
        </label>
        <div className="flex gap-2">
          <button type="button" className={BOUTON_DIALOGUE} onClick={onRetour}>
            Retour
          </button>
          <button type="submit" className={`${BOUTON_DIALOGUE} bg-primary text-primary-foreground`}>
            Écarter
          </button>
        </div>
      </form>
    </div>
  );
}

const BOUTON_DIALOGUE = "flex-1 rounded-md border border-border px-3 py-2 text-sm";
