import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";
import { BOUTON, BOUTON_PRINCIPAL, MessageDErreur, messageDErreur, useAction } from "./actions";

type RelectureLue = components["schemas"]["Relecture"];
type Signalement = RelectureLue["signalements"][number];
type FaitNouveau = RelectureLue["faits_nouveaux"][number];

/** Le diff unifié que la confirmation ferait à la Fiche projet : les lignes ajoutées en vert. */
function DiffDeFiche({ diff }: { diff: string }) {
  if (!diff) return <p className="text-xs text-muted-foreground">Déjà dans la Fiche projet.</p>;
  return (
    <pre
      className="overflow-x-auto rounded-md bg-muted p-2 text-xs"
      aria-label="Diff de la Fiche projet"
    >
      {diff
        .split("\n")
        .filter((ligne) => ligne !== "")
        .map((ligne, i) => (
          <span
            key={i}
            className={cn(
              "block",
              ligne.startsWith("+") && "bg-green-100",
              ligne.startsWith("-") && "bg-red-100",
            )}
          >
            {ligne}
          </span>
        ))}
    </pre>
  );
}

/** La proposition d'ajout à une Fiche projet du geste Fait nouveau (#115) : le texte est
 * l'affirmation signalée, la Fiche celle de la citation ; l'utilisateur retouche, voit le diff, puis
 * confirme (le commit dans le Dépôt emploi) ou abandonne (rien n'est écrit). */
function FormulaireDeFaitNouveau({
  relecture,
  fait,
  onAbandon,
}: {
  relecture: RelectureLue;
  fait: FaitNouveau;
  onAbandon: () => void;
}) {
  const dossier = relecture.dossier;
  const [fiche, setFiche] = useState(fait.fiche_id ?? "");
  const [texte, setTexte] = useState(fait.texte);
  const [propose, setPropose] = useState({ fiche, texte });
  useEffect(() => {
    const minuteur = setTimeout(() => setPropose({ fiche, texte }), 250);
    return () => clearTimeout(minuteur);
  }, [fiche, texte]);
  const path = { dossier, affirmation_id: fait.affirmation_id };
  const apercu = useQuery({
    queryKey: ["apercu-fait-nouveau", dossier, fait.affirmation_id, propose.fiche, propose.texte],
    enabled: propose.fiche !== "" && propose.texte.trim() !== "",
    queryFn: async () => {
      const { data, error, response } = await api.POST(
        "/api/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau/apercu",
        {
          params: { path },
          body: { fiche_id: propose.fiche, texte: propose.texte },
        },
      );
      if (!data) throw new Error(messageDErreur(response, error));
      return data.diff;
    },
  });
  const confirmation = useAction(dossier, (corps: { fiche_id: string; texte: string }) =>
    api.POST("/api/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau", {
      params: { path },
      body: corps,
    }),
  );
  return (
    <form
      aria-label={`Fait nouveau : ${fait.texte}`}
      className="mt-2 flex flex-col gap-2 rounded-md border border-border p-2"
      onSubmit={(e) => {
        e.preventDefault();
        confirmation.action.mutate({ fiche_id: fiche, texte: texte.trim() });
      }}
    >
      <label className="text-sm" htmlFor={`fait-fiche-${fait.affirmation_id}`}>
        Fiche projet
      </label>
      <select
        id={`fait-fiche-${fait.affirmation_id}`}
        value={fiche}
        onChange={(e) => setFiche(e.target.value)}
        className="rounded-md border border-border p-2 text-sm"
      >
        <option value="">Choisir une Fiche projet</option>
        {relecture.fiches_projet.map((f) => (
          <option key={f.id} value={f.id}>
            {f.titre}
          </option>
        ))}
      </select>
      <label className="text-sm" htmlFor={`fait-texte-${fait.affirmation_id}`}>
        Fait à ajouter
      </label>
      <textarea
        id={`fait-texte-${fait.affirmation_id}`}
        value={texte}
        onChange={(e) => setTexte(e.target.value)}
        rows={2}
        className="rounded-md border border-border p-2 text-sm"
      />
      {apercu.data !== undefined && <DiffDeFiche diff={apercu.data} />}
      {apercu.error && <MessageDErreur message={apercu.error.message} />}
      <div className="flex gap-2">
        <button
          type="submit"
          className={BOUTON_PRINCIPAL}
          disabled={!fiche || !texte.trim() || confirmation.action.isPending}
        >
          Confirmer
        </button>
        <button type="button" className={BOUTON} onClick={onAbandon}>
          Abandonner
        </button>
      </div>
      <MessageDErreur message={confirmation.erreur} />
    </form>
  );
}

/** Sous un signalement au geste Fait nouveau : la proposition d'ajout, ou ce qui a été commité.
 * « Abandonner » n'écrit rien et se rouvre (« Proposer l'ajout… », ou en changeant de geste) ;
 * l'abandon n'est pas gardé au rechargement. Hors du Tour de relecture en cours, qui réécrit le
 * Dossier ; après « prête », une proposition reste confirmable (l'ajout porte sur tout le
 * Dépôt emploi). */
export function PropositionDeFaitNouveau({
  relecture,
  signalement,
}: {
  relecture: RelectureLue;
  signalement: Signalement;
}) {
  const [abandonnee, setAbandonnee] = useState(false);
  const geste = signalement.geste;
  useEffect(() => setAbandonnee(false), [geste]);
  const fait = relecture.faits_nouveaux.find((f) => f.affirmation_id === signalement.id);
  if (!fait) return null;
  if (fait.confirme) {
    const fiche = relecture.fiches_projet.find((f) => f.id === fait.fiche_id);
    return (
      <p className="mt-1 text-sm">
        Ajouté à la Fiche projet « {fiche?.titre ?? fait.fiche_id} » : « {fait.texte} »
      </p>
    );
  }
  if (geste !== "fait_nouveau" || relecture.retour_en_cours !== null) return null;
  if (abandonnee)
    return (
      <button type="button" className={cn(BOUTON, "mt-2")} onClick={() => setAbandonnee(false)}>
        Proposer l'ajout à une Fiche projet
      </button>
    );
  return (
    <FormulaireDeFaitNouveau
      relecture={relecture}
      fait={fait}
      onAbandon={() => setAbandonnee(true)}
    />
  );
}
