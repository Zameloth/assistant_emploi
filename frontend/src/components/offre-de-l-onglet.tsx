import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/api/client";
import {
  BOUTON,
  BOUTON_PRINCIPAL,
  MessageDErreur,
  messageDErreur,
} from "@/components/candidatures/actions";
import { type Pont, usePageDeLOnglet, usePont } from "@/lib/pont";

/** « Lire cette Offre » (#128) : dans le panneau de l'extension, quand l'onglet affiché est la page
 * d'une Offre dont le worker n'a pas pu lire le texte complet. Rien n'est lu sans geste. */
export function OffreDeLOnglet() {
  const pont = usePont();
  const url = usePageDeLOnglet();
  // `key` : l'état d'une lecture ne passe pas d'une page à l'autre.
  return pont && url ? <Proposition key={url} pont={pont} url={url} /> : null;
}

function Proposition({ pont, url }: { pont: Pont; url: string }) {
  const queryClient = useQueryClient();
  const offre = useQuery({
    queryKey: ["offre-de-l-onglet", url],
    queryFn: async () => (await api.POST("/api/navigateur/offre", { body: { url } })).data ?? null,
    retry: false,
  }).data;
  const lecture = useMutation({
    mutationFn: async () => {
      const body = await pont.lireOffre(url);
      const { data, response, error } = await api.POST("/api/navigateur/offre/texte", { body });
      if (!data) throw new Error(messageDErreur(response, error));
      return data;
    },
    onSuccess: ({ offre_id }) => {
      void queryClient.invalidateQueries({ queryKey: ["offre", String(offre_id)] });
      void queryClient.invalidateQueries({ queryKey: ["tri"] });
      void queryClient.invalidateQueries({ queryKey: ["labels"] });
    },
  });
  if (!offre && !lecture.data) return null;
  return (
    <section
      aria-label="Offre de l'onglet"
      className="flex flex-col items-start gap-2 border-b border-border bg-muted p-3 text-sm"
    >
      {lecture.data ? (
        <p role="status">
          Texte de l'Offre enregistré,{" "}
          {lecture.data.adequation_relancee ? "Adéquation relancée." : "Adéquation inchangée."}
        </p>
      ) : (
        offre && (
          <>
            <p>
              Texte complet manquant : <strong>{offre.titre}</strong>
              {offre.entreprise && ` chez ${offre.entreprise}`}
            </p>
            {offre.url_ats && (
              <a
                className={BOUTON_PRINCIPAL}
                href={offre.url_ats}
                target="_blank"
                rel="noopener noreferrer"
              >
                Ouvrir l'Offre sur son ATS
              </a>
            )}
            <button
              type="button"
              className={offre.url_ats ? BOUTON : BOUTON_PRINCIPAL}
              disabled={lecture.isPending}
              onClick={() => lecture.mutate()}
            >
              {offre.url_ats ? "Lire quand même sur LinkedIn" : "Lire cette Offre"}
            </button>
            <MessageDErreur message={lecture.error?.message ?? null} />
          </>
        )
      )}
    </section>
  );
}
