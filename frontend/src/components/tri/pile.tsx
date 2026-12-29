import { type ReactNode, useEffect, useRef } from "react";
import { cn } from "@/lib/utils";

/** La progression d'une pile : Offres traitées sur le total. */
export function Jauge({
  traitees,
  total,
  nom = "Progression du Tri",
}: {
  traitees: number;
  total: number;
  nom?: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <div
        role="progressbar"
        aria-label={nom}
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={traitees}
        aria-valuetext={`${traitees} sur ${total}`}
        className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
      >
        <div
          className="h-full bg-primary transition-all"
          style={{ width: total ? `${(traitees / total) * 100}%` : "0%" }}
        />
      </div>
      <span aria-hidden className="shrink-0 text-sm tabular-nums text-muted-foreground">
        {traitees}/{total}
      </span>
    </div>
  );
}

/**
 * Les classes d'une page à pile. Avec `defilementSepare` (sur PC), l'en-tête reste fixe et la pile
 * et la carte défilent chacune dans leur zone, à hauteur d'écran ; sinon (téléphone), la page
 * défile d'un bloc.
 */
export const dispositionDePile = (defilementSepare: boolean) => ({
  cadre: cn("flex flex-col gap-4 p-4", defilementSepare && "h-dvh"),
  grille: cn(
    defilementSepare &&
      "grid min-h-48 flex-1 grid-cols-[16rem_1fr] grid-rows-[minmax(0,1fr)] gap-4",
  ),
  carte: cn("flex flex-col gap-3", defilementSepare && "min-h-0 overflow-y-auto"),
});

type OffreDeLaListe = { id: number; entreprise: string };

/** La liste de la pile, sur PC : l'Offre courante en gras, `detail` sous son entreprise. Elle défile
 * dans sa propre zone. */
export function ListeDePile<O extends OffreDeLaListe>({
  pile,
  courante,
  onChoisir,
  detail,
  avant,
  nom = "Pile",
}: {
  pile: O[];
  courante: O;
  onChoisir: (offre: O) => void;
  detail: (offre: O) => ReactNode;
  /** Ce qui précède l'entreprise (par exemple le badge d'Alerte immédiate). */
  avant?: (offre: O) => ReactNode;
  nom?: string;
}) {
  return (
    <div data-defilement="pile" className="min-h-0 overflow-y-auto">
      <ul aria-label={nom} className="flex flex-col gap-1">
        {pile.map((o) => (
          <li key={o.id}>
            <button
              type="button"
              aria-current={o.id === courante.id ? "true" : undefined}
              onClick={() => onChoisir(o)}
              className={cn(
                "w-full rounded-md px-3 py-2 text-left hover:bg-muted",
                o.id === courante.id && "bg-muted font-medium",
              )}
            >
              {avant?.(o)}
              {o.entreprise}
              <span className="block text-xs text-muted-foreground">{detail(o)}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Une frappe destinée à un champ de saisie n'est pas un raccourci. */
export function dansUnChamp(cible: EventTarget | null): boolean {
  return (
    cible instanceof HTMLElement &&
    (cible.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(cible.tagName))
  );
}

/**
 * Les raccourcis clavier d'une pile : J et K déplacent la sélection, chaque touche de
 * `raccourcis` fait son geste sur l'Offre courante. Inactifs en saisie, avec Ctrl, Alt ou Méta,
 * ou tant que `bloque` (un dialogue est ouvert).
 */
export function useClavierDePile<O extends { id: number }, G extends string>({
  actif = true,
  bloque = false,
  pile,
  index,
  courante,
  onChoisir,
  raccourcis,
  onGeste,
}: {
  actif?: boolean;
  bloque?: boolean;
  pile: O[];
  index: number;
  courante: O | undefined;
  onChoisir: (offre: O) => void;
  raccourcis: Record<string, G>;
  onGeste: (offre: O, geste: G) => void;
}) {
  // L'écouteur est posé une fois ; il lit l'état du dernier rendu.
  const clavier = useRef<(e: KeyboardEvent) => void>(() => {});
  clavier.current = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey || bloque || dansUnChamp(e.target)) return;
    const touche = e.key.toLowerCase();
    if (touche === "j" || touche === "k") {
      const voisine = pile[index + (touche === "j" ? 1 : -1)];
      if (voisine) onChoisir(voisine);
    } else if (courante && raccourcis[touche]) {
      onGeste(courante, raccourcis[touche]);
    } else {
      return;
    }
    e.preventDefault();
  };
  useEffect(() => {
    if (!actif) return;
    const ecouter = (e: KeyboardEvent) => clavier.current(e);
    window.addEventListener("keydown", ecouter);
    return () => window.removeEventListener("keydown", ecouter);
  }, [actif]);
}
