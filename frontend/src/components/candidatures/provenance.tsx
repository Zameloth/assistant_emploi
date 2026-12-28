import type { Candidature } from "./libelles";

/** La Source de l'Envoi (« inconnue » comprise) et la mention « importée » d'une Candidature
 * passée ; rien pour une Candidature de l'assistant pas encore envoyée. */
export function Provenance({ candidature }: { candidature: Candidature }) {
  const mentions = [
    candidature.source_envoi && `Source : ${candidature.source_envoi}`,
    candidature.importee && "importée",
  ].filter(Boolean);
  if (mentions.length === 0) return null;
  return <span className="mt-1 block text-xs text-muted-foreground">{mentions.join(" · ")}</span>;
}
