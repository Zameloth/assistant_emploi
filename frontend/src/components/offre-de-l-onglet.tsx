import { useEffect, useRef } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import {
  BOUTON,
  BOUTON_PRINCIPAL,
  MessageDErreur,
  messageDErreur,
} from "@/components/candidatures/actions";
import { Rattachement } from "@/components/rattachement";
import { useOuverture } from "@/lib/ouverture";
import { useTextePose } from "@/lib/texte-pose";
import { type Pont, useLectureDemandee, usePageDeLOnglet, usePont } from "@/lib/pont";

/** « Lire cette Offre » (#128) : dans le panneau de l'extension, quand l'onglet affiché est la page
 * d'une Offre dont le worker n'a pas pu lire le texte complet. Rien n'est lu sans geste : ce bouton,
 * ou « Lire cette Offre » au clic droit dans la page. */
export function OffreDeLOnglet() {
  const pont = usePont();
  const url = usePageDeLOnglet();
  // `key` : l'état d'une lecture ne passe pas d'une page à l'autre.
  return pont && url ? <Proposition key={url} pont={pont} url={url} /> : null;
}

function Proposition({ pont, url }: { pont: Pont; url: string }) {
  const textePose = useTextePose();
  const demande = useLectureDemandee();
  const recherche = useQuery({
    queryKey: ["offre-de-l-onglet", url],
    queryFn: async () => (await api.POST("/api/navigateur/offre", { body: { url } })).data ?? null,
    retry: false,
  });
  const offre = recherche.data;
  const ouverture = useOuverture(offre?.offre_id ?? null);
  const lecture = useMutation({
    mutationFn: async () => {
      const body = await pont.lireOffre(url);
      const { data, response, error } = await api.POST("/api/navigateur/offre/texte", { body });
      if (!data) throw new Error(messageDErreur(response, error));
      return data;
    },
    onSuccess: ({ offre_id }) => textePose(offre_id),
  });
  // Le clic droit vaut le bouton « Lire cette Offre », une fois par clic. Si l'ATS est connu, il ne
  // lit pas : la proposition oriente d'abord vers lui (ADR 0006).
  const traitee = useRef<typeof demande>(null);
  const { mutate, isPending, data: lue } = lecture;
  useEffect(() => {
    if (demande?.url !== url || !offre || traitee.current === demande) return;
    traitee.current = demande;
    if (!offre.url_ats && !isPending && !lue) mutate();
  }, [demande, url, offre, isPending, lue, mutate]);
  if (!offre && !lecture.data) {
    return recherche.isSuccess ? (
      <Rattachement pont={pont} url={url}>
        {demande?.url === url && (
          <p role="status" className="border-b border-border bg-muted p-3 text-sm">
            Aucune Offre à lire sur cette page : elle n'est pas dans l'app, ou son texte y est déjà.
          </p>
        )}
      </Rattachement>
    ) : null;
  }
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
                {...ouverture}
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
