import { type ReactNode, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import {
  BOUTON_PRINCIPAL,
  MessageDErreur,
  messageDErreur,
} from "@/components/candidatures/actions";
import { Fusion, LienOffre, nomDeLOffre as nom } from "@/components/fusion";
import type { Pont } from "@/lib/pont";
import { useTextePose } from "@/lib/texte-pose";

type OffreDeLaPage = components["schemas"]["OffreDeLaPage"];

/** « Rattacher cette page » (#152) : dans le panneau, quand « Postuler » a mené à une page que l'app
 * ne connaît pas, la rattache à la dernière Offre ouverte dans l'app. Rien n'est lu ni rattaché avant
 * le clic. Si la page est déjà celle d'une autre Offre, propose de fusionner les deux (#153). Affiche
 * `children` s'il n'y a rien à rattacher. */
export function Rattachement({
  pont,
  url,
  children,
}: {
  pont: Pont;
  url: string;
  children: ReactNode;
}) {
  const textePose = useTextePose();
  const [fusionnee, setFusionnee] = useState<{ gardee: OffreDeLaPage; enFile: boolean } | null>(
    null,
  );
  const recherche = useQuery({
    queryKey: ["offre-a-rattacher", url],
    queryFn: async () =>
      (await api.POST("/api/navigateur/offre/a-rattacher", { body: { url } })).data ?? null,
    // L'app elle-même, ouverte dans un onglet, n'est pas la page d'une entreprise.
    enabled: URL.parse(url)?.origin !== window.location.origin,
    retry: false,
  });
  const rattachement = useMutation({
    mutationFn: async (offre: OffreDeLaPage) => {
      const page = await pont.lireOffre(url);
      const { data, response, error } = await api.POST("/api/navigateur/offre/rattachement", {
        body: { offre_id: offre.offre_id, page },
      });
      if (data) return { offre, dejaCelleDe: null, relancee: data.adequation_relancee };
      const dejaCelleDe = error && "deja_celle_de" in error ? error.deja_celle_de : null;
      if (!dejaCelleDe) throw new Error(messageDErreur(response, error));
      return { offre, dejaCelleDe, relancee: false };
    },
    onSuccess: ({ offre, dejaCelleDe }) => {
      if (!dejaCelleDe) textePose(offre.offre_id);
    },
  });
  const fini = rattachement.data;
  const offre = fini?.offre ?? recherche.data;
  if (fusionnee)
    return (
      <Bandeau>
        <p role="status">
          Offres fusionnées : <LienOffre offre={fusionnee.gardee} />.
          {fusionnee.enFile && " Adéquation mise en file."}
        </p>
      </Bandeau>
    );
  if (!offre) return children;
  const autre = fini ? fini.dejaCelleDe : recherche.data?.deja_celle_de;
  return (
    <Bandeau>
      {autre ? (
        <>
          <p role="status">
            Cette page est déjà celle d'une autre Offre : <LienOffre offre={autre} />. Elle ne peut
            pas être rattachée à {nom(offre)}. Si c'est le même poste, les deux Offres peuvent
            fusionner.
          </p>
          <Fusion gardee={autre} absorbee={offre} onFusionnee={setFusionnee} />
        </>
      ) : fini ? (
        <p role="status">
          Page rattachée à {nom(offre)}.{fini.relancee && " Adéquation relancée."}
        </p>
      ) : (
        <>
          <p>
            Page inconnue de l'app. Dernière Offre ouverte : <strong>{nom(offre)}</strong>
          </p>
          <button
            type="button"
            className={BOUTON_PRINCIPAL}
            disabled={rattachement.isPending}
            onClick={() => rattachement.mutate(offre)}
          >
            Rattacher cette page à {nom(offre)}
          </button>
          <MessageDErreur message={rattachement.error?.message ?? null} />
        </>
      )}
    </Bandeau>
  );
}

function Bandeau({ children }: { children: ReactNode }) {
  return (
    <section
      aria-label="Page à rattacher"
      className="flex flex-col items-start gap-2 border-b border-border bg-muted p-3 text-sm"
    >
      {children}
    </section>
  );
}
