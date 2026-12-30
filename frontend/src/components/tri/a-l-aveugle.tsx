import { api } from "@/api/client";
import { BOUTON } from "@/components/candidatures/actions";
import { OuLireLOffre, OuvrirLOffre } from "@/components/tri/a-lire";
import { detail, type GesteEnAttente, type OffreDuGeste } from "@/components/tri/gestes";
import {
  BoutonsLabel,
  ecrireLabel,
  type GesteLabel,
  LIBELLES_LABEL,
} from "@/components/tri/labels";
import { cn } from "@/lib/utils";

/** Les gestes d'une Offre à l'aveugle, au Tri et dans l'onglet Labels : son Label si elle a un
 * texte, même partiel ; « Texte indisponible », qui la sort du golden set, tant que ce texte n'est
 * pas complet (#150). */
export type GesteALAveugle = GesteLabel | "texte_indisponible";

export const LIBELLES_A_L_AVEUGLE: Record<GesteALAveugle, string> = {
  ...LIBELLES_LABEL,
  texte_indisponible: "Texte indisponible",
};

type OffreALAveugle = {
  id: number;
  a_l_aveugle: boolean;
  texte: string | null;
  texte_partiel: boolean;
  url: string | null;
};

/** L'Offre se lit avant son Label. Seule l'absence de texte en décide : rien de l'Adéquation. */
export const sansTexteALAveugle = (offre: Pick<OffreALAveugle, "a_l_aveugle" | "texte">) =>
  offre.a_l_aveugle && !offre.texte;

/** L'Offre peut sortir du golden set : aucun texte, ou un extrait dont la page n'existe plus. */
const peutSortir = (offre: Omit<OffreALAveugle, "id" | "url">) =>
  offre.a_l_aveugle && (!offre.texte || offre.texte_partiel);

/** Le geste vaut pour l'Offre, qu'il vienne d'un bouton, d'un swipe ou d'une touche. */
export const gestePermis = (offre: Omit<OffreALAveugle, "id" | "url">, geste: GesteALAveugle) =>
  geste === "texte_indisponible" ? peutSortir(offre) : !sansTexteALAveugle(offre);

/** Écrit le Label, ou sort l'Offre du golden set. */
export async function ecrireALAveugle({
  geste,
  ...attente
}: GesteEnAttente<OffreDuGeste, GesteALAveugle>): Promise<void> {
  if (geste !== "texte_indisponible") return ecrireLabel({ ...attente, geste });
  const { error, response } = await api.POST("/api/labels/{offre_id}/texte-indisponible", {
    params: { path: { offre_id: attente.offre.id } },
  });
  if (!response.ok) throw new Error(detail(error, response.status));
}

/** Go et no-go, et la sortie si le texte n'est qu'un extrait ; sans texte, ce qu'il faut faire
 * d'abord. */
export function GestesALAveugle({
  offre,
  onGeste,
  avecRaccourcis,
  desactives = false,
}: {
  offre: OffreALAveugle;
  onGeste: (geste: GesteALAveugle) => void;
  avecRaccourcis: boolean;
  desactives?: boolean;
}) {
  const indisponible = (
    <button
      type="button"
      className={cn(BOUTON, "flex-1")}
      disabled={desactives}
      onClick={() => onGeste("texte_indisponible")}
    >
      {LIBELLES_A_L_AVEUGLE.texte_indisponible}
    </button>
  );
  if (!sansTexteALAveugle(offre)) {
    return (
      <>
        <BoutonsLabel avecRaccourcis={avecRaccourcis} desactives={desactives} onGeste={onGeste} />
        {peutSortir(offre) && <div className="flex">{indisponible}</div>}
      </>
    );
  }
  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm">
        {offre.url
          ? "Cette Offre n'a aucun texte : à lire avant de donner votre Label."
          : "Cette Offre n'a aucun texte, ni page à ouvrir."}
      </p>
      <div className="flex items-center gap-2">
        {offre.url && <OuvrirLOffre id={offre.id} url={offre.url} />}
        {indisponible}
      </div>
      {offre.url && <OuLireLOffre />}
    </div>
  );
}
