import { BOUTON, BOUTON_PRINCIPAL } from "@/components/candidatures/actions";
import type { Offre } from "@/components/tri/adequation";
import { cn } from "@/lib/utils";
import { usePont } from "@/lib/pont";

/** Le lien vers la page de l'Offre, dans un nouvel onglet. */
export function OuvrirLOffre({ url }: { url: string }) {
  return (
    <a
      className={cn(BOUTON_PRINCIPAL, "flex-1 text-center")}
      href={url}
      target="_blank"
      rel="noopener noreferrer"
    >
      Ouvrir l'Offre
    </a>
  );
}

/** Où se fait la lecture : par « Lire cette Offre », que seul le panneau de l'extension propose. */
export function OuLireLOffre() {
  const dansLePanneau = usePont() !== null;
  return (
    <p className="text-sm text-muted-foreground">
      {dansLePanneau
        ? "Ouvrez l'Offre, puis clic droit dans sa page, ou « Lire cette Offre » en haut du panneau."
        : "La lecture se fait sur PC, avec l'extension."}
    </p>
  );
}

/** Les gestes propres à la file « À lire » (#149) : ouvrir la page de l'Offre, passer à la suivante.
 * La lecture elle-même est « Lire cette Offre », que le panneau de l'extension propose sur la page
 * ouverte (`OffreDeLOnglet`) : ici, on ne fait que dire où la trouver. */
export function GestesDeLecture({
  offre,
  rang,
  total,
  onSuivante,
}: {
  offre: Offre;
  /** Sa place dans la file, à partir de 0. */
  rang: number;
  total: number;
  onSuivante: () => void;
}) {
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center gap-2">
        {offre.url && <OuvrirLOffre url={offre.url} />}
        <button
          type="button"
          className={cn(BOUTON, "flex-1")}
          disabled={total < 2}
          onClick={onSuivante}
        >
          Suivante
        </button>
      </div>
      <p className="text-sm text-muted-foreground">
        Offre {rang + 1} sur {total}
      </p>
      <OuLireLOffre />
    </div>
  );
}
