import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";

/** Ce qu'il faut poser sur le lien vers la page d'une Offre : dit à l'app que l'utilisateur l'ouvre,
 * pour que le panneau de l'extension propose de lui rattacher la page de l'entreprise (#152). Un
 * échec ne retient pas l'ouverture. `null` : une Candidature sans Offre en base. */
export function useOuverture(offreId: number | null) {
  const queryClient = useQueryClient();
  const noter = () => {
    if (offreId === null) return;
    void api
      .POST("/api/offres/{offre_id}/ouverture", { params: { path: { offre_id: offreId } } })
      .then(() => queryClient.invalidateQueries({ queryKey: ["offre-a-rattacher"] }))
      .catch((erreur: unknown) => console.error(erreur));
  };
  return {
    onClick: noter,
    /** Le clic du milieu ouvre aussi la page. */
    onAuxClick: (evenement: { button: number }) => {
      if (evenement.button === 1) noter();
    },
  };
}
