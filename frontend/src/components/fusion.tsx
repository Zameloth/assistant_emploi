import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import {
  BOUTON,
  BOUTON_PRINCIPAL,
  MessageDErreur,
  messageDErreur,
} from "@/components/candidatures/actions";
import { LIBELLES_DECISION } from "@/lib/libelles-suivi";

type OffreDeLaPage = components["schemas"]["OffreDeLaPage"];
type OffreAFusionner = components["schemas"]["OffreAFusionner"];

export const nomDeLOffre = ({ titre, entreprise }: OffreDeLaPage) =>
  [titre, entreprise].filter(Boolean).join(", ");

export function LienOffre({ offre }: { offre: OffreDeLaPage }) {
  return (
    <Link
      to="/offres/$id"
      params={{ id: String(offre.offre_id) }}
      className="text-primary underline"
    >
      {nomDeLOffre(offre)}
    </Link>
  );
}

const avecVille = (offre: OffreAFusionner) =>
  [nomDeLOffre(offre), offre.ville].filter(Boolean).join(", ");

/** « Fusionner » (#153) : `absorbee`, l'Offre d'une Source généraliste, disparaît dans `gardee`, celle de
 * l'entreprise. Montre d'abord les deux Offres et la décision gardée ; rien ne change avant la
 * confirmation. */
export function Fusion({
  gardee,
  absorbee,
  onFusionnee,
}: {
  gardee: OffreDeLaPage;
  absorbee: OffreDeLaPage;
  onFusionnee: (faite: { gardee: OffreDeLaPage; enFile: boolean }) => void;
}) {
  const queryClient = useQueryClient();
  const [ouverte, setOuverte] = useState(false);
  const chemin = { offre_id: gardee.offre_id };
  const apercu = useQuery({
    queryKey: ["fusion", gardee.offre_id, absorbee.offre_id],
    queryFn: async () => {
      const { data, response, error } = await api.GET("/api/offres/{offre_id}/fusion", {
        params: { path: chemin, query: { absorbee: absorbee.offre_id } },
      });
      if (!data) throw new Error(messageDErreur(response, error));
      return data;
    },
    enabled: ouverte,
    // Une décision prise depuis change ce qui sera gardé.
    gcTime: 0,
    retry: false,
  });
  const fusion = useMutation({
    mutationFn: async () => {
      const { data, response, error } = await api.POST("/api/offres/{offre_id}/fusion", {
        params: { path: chemin },
        body: { absorbee: absorbee.offre_id },
      });
      if (!data) throw new Error(messageDErreur(response, error));
      return data;
    },
    onSuccess: (faite) => {
      onFusionnee({ gardee, enFile: faite.adequation_en_file });
      // La fiche de l'Offre absorbée oublie ce qu'elle montrait : elle n'existe plus.
      void queryClient.resetQueries({ queryKey: ["offre", String(absorbee.offre_id)] });
      for (const queryKey of [
        ["offre", String(gardee.offre_id)],
        ["offre-a-rattacher"],
        ["tri"],
        ["labels"],
        ["candidatures"],
        ["envoi"],
      ])
        void queryClient.invalidateQueries({ queryKey });
    },
  });

  if (!ouverte)
    return (
      <button type="button" className={BOUTON} onClick={() => setOuverte(true)}>
        Fusionner
      </button>
    );
  const vu = apercu.data;
  return (
    <>
      {vu?.refus && <MessageDErreur message={vu.refus} />}
      {vu && !vu.refus && (
        <>
          <ul className="flex flex-col gap-1">
            <li>
              Offre gardée : <strong>{avecVille(vu.gardee)}</strong>
            </li>
            <li>
              Offre qui disparaît : <strong>{avecVille(vu.absorbee)}</strong>
            </li>
            <li>Décision gardée : {vu.decision ? LIBELLES_DECISION[vu.decision] : "aucune"}</li>
          </ul>
          <p>Une fusion ne s'annule pas.</p>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        {vu && !vu.refus && (
          <button
            type="button"
            className={BOUTON_PRINCIPAL}
            disabled={fusion.isPending}
            onClick={() => fusion.mutate()}
          >
            Fusionner les deux Offres
          </button>
        )}
        <button
          type="button"
          className={BOUTON}
          disabled={fusion.isPending}
          onClick={() => {
            fusion.reset();
            setOuverte(false);
          }}
        >
          {vu?.refus ? "Fermer" : "Annuler"}
        </button>
      </div>
      <MessageDErreur message={(fusion.error ?? apercu.error)?.message ?? null} />
    </>
  );
}
