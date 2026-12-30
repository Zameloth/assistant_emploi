import { BOUTON, BOUTON_PRINCIPAL } from "@/components/candidatures/actions";
import type { Offre } from "@/components/tri/adequation";
import { cn } from "@/lib/utils";
import { useOuverture } from "@/lib/ouverture";
import { usePont } from "@/lib/pont";

/** Le lien vers la page de l'Offre, dans un nouvel onglet ; `secondaire` à côté d'autres gestes. */
export function OuvrirLOffre({
  id,
  url,
  secondaire = false,
}: {
  id: number;
  url: string;
  secondaire?: boolean;
}) {
  const ouverture = useOuverture(id);
  return (
    <a
      {...ouverture}
      className={cn(secondaire ? BOUTON : BOUTON_PRINCIPAL, "flex-1 text-center")}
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

/** Ce qui manque au texte de l'Offre, et sa page pour le compléter ; rien si le texte est complet, ou
 * sans page à ouvrir. Les gestes de l'Offre restent possibles. */
export function TexteACompleter({
  offre,
}: {
  offre: Pick<Offre, "id" | "url" | "texte" | "texte_partiel">;
}) {
  if (!offre.url || (offre.texte && !offre.texte_partiel)) return null;
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm">
        {offre.texte
          ? "Le texte de cette Offre n'est qu'un extrait."
          : "Cette Offre n'a aucun texte."}
      </p>
      <div className="flex">
        <OuvrirLOffre id={offre.id} url={offre.url} secondaire />
      </div>
      <OuLireLOffre />
    </div>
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
        {offre.url && <OuvrirLOffre id={offre.id} url={offre.url} />}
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
