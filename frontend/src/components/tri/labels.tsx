import { api } from "@/api/client";
import { cn } from "@/lib/utils";
import { detail, type GesteEnAttente, type OffreDuGeste } from "./gestes";

/** Le Label donné : go, ou no-go avec son motif facultatif. */
export type GesteLabel = "go" | "no_go";

export const LIBELLES_LABEL: Record<GesteLabel, string> = { go: "Go", no_go: "No-go" };
const TOUCHES: Record<GesteLabel, string> = { go: "G", no_go: "N" };
export const RACCOURCIS_LABEL: Record<string, GesteLabel> = { g: "go", n: "no_go" };

/** L'API a refusé le Label : `statut` 409 si l'Offre a déjà le sien. */
export class LabelRefuse extends Error {
  constructor(
    message: string,
    readonly statut: number,
  ) {
    super(message);
  }
}

/** Écrit le Label dans le golden set du Dépôt emploi, par le service Dépôt. */
export async function ecrireLabel({
  offre,
  geste,
  motif,
}: GesteEnAttente<OffreDuGeste, GesteLabel>) {
  const { error, response } = await api.POST("/api/labels/{offre_id}", {
    params: { path: { offre_id: offre.id } },
    body: { valeur: geste, ...motif },
  });
  if (!response.ok) throw new LabelRefuse(detail(error, response.status), response.status);
}

/** Les deux boutons du Label, no-go d'abord (à gauche, comme le swipe). */
export function BoutonsLabel({
  onGeste,
  avecRaccourcis,
  desactives = false,
}: {
  onGeste: (geste: GesteLabel) => void;
  avecRaccourcis: boolean;
  desactives?: boolean;
}) {
  return (
    <div className="flex gap-2">
      {(["no_go", "go"] as const).map((geste) => (
        <button
          key={geste}
          type="button"
          disabled={desactives}
          aria-keyshortcuts={avecRaccourcis ? TOUCHES[geste] : undefined}
          onClick={() => onGeste(geste)}
          className={cn(
            "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted",
            "disabled:opacity-50",
            geste === "go" && "bg-primary text-primary-foreground hover:bg-primary/90",
          )}
        >
          {LIBELLES_LABEL[geste]}
        </button>
      ))}
    </div>
  );
}
