import { useQueryClient } from "@tanstack/react-query";

/** À appeler quand l'Offre a reçu un texte : sa fiche, le Tri et les Labels se relisent. */
export function useTextePose() {
  const queryClient = useQueryClient();
  return (offreId: number) => {
    for (const queryKey of [["offre", String(offreId)], ["tri"], ["labels"]])
      void queryClient.invalidateQueries({ queryKey });
  };
}
