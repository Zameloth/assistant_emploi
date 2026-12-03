import createClient from "openapi-fetch";
import type { paths } from "@/api/schema";

/** Même origine que la SPA (ADR 0002) : pas de CORS, pas d'URL de base à configurer. */
export function creerClient(fetch?: (requete: Request) => Promise<Response>) {
  return createClient<paths>({
    baseUrl: window.location.origin,
    // `fetch` global résolu à l'appel (et non à la création) : les tests peuvent le remplacer.
    fetch: fetch ?? ((requete) => globalThis.fetch(requete)),
  });
}

export const api = creerClient();
