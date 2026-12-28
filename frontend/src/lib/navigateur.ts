import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";

/** Le navigateur supervisé vu de l'app : l'adresse de Neko (`NEKO_URL`) et les origines de
 * l'extension (`ORIGINES_EXTENSION`). Lu seulement là où il sert. */
export function useNavigateur(actif: boolean) {
  return useQuery({
    queryKey: ["navigateur"],
    enabled: actif,
    staleTime: Number.POSITIVE_INFINITY,
    queryFn: async () => (await api.GET("/api/navigateur")).data ?? null,
  });
}
