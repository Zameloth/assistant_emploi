import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

export const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";
export const BOUTON_PRINCIPAL = `${BOUTON} bg-primary text-primary-foreground hover:bg-primary/90`;

/** Le message d'une réponse en erreur : son `detail` s'il est un texte (le serveur y dit
 * pourquoi), sinon le statut (un 422 de validation porte un tableau, pas un message). */
export function messageDErreur(response: Response, error?: unknown): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  return typeof detail === "string" ? detail : `Échec (${response.status})`;
}

/** Une action de la Relecture : son erreur s'affiche, puis la Relecture et le pipeline se
 * relisent. */
export function useAction<T>(
  dossier: string,
  appel: (variables: T) => Promise<{ response: Response; error?: unknown }>,
) {
  const queryClient = useQueryClient();
  const [erreur, setErreur] = useState<string | null>(null);
  const action = useMutation({
    mutationFn: async (variables: T) => {
      const { response, error } = await appel(variables);
      if (!response.ok) throw new Error(messageDErreur(response, error));
    },
    onMutate: () => setErreur(null),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["relecture", dossier] }),
        queryClient.invalidateQueries({ queryKey: ["candidatures"] }),
      ]),
    onError: (e: Error) => setErreur(e.message),
  });
  return { action, erreur };
}

export function MessageDErreur({ message }: { message: string | null }) {
  return message ? (
    <p role="alert" className="mt-2 text-sm text-destructive">
      {message}
    </p>
  ) : null;
}
