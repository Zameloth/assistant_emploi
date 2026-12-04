import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { AdequationDepliee, EnTeteOffre } from "@/components/tri/adequation";
import {
  DialogueMotif,
  demandeUnMotif,
  type Geste,
  LIBELLES_GESTES,
  ToastAnnuler,
  useGestesDifferes,
} from "@/components/tri/gestes";
import { cn } from "@/lib/utils";

type Fiche = components["schemas"]["FicheAffichee"];

const BOUTON = "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted";

function decision(fiche: Fiche): string | null {
  switch (fiche.decision) {
    case "postulee":
      return "Je postule · Candidature créée";
    case "ecartee":
      return `Pas intéressé${fiche.label?.motif ? ` · ${fiche.label.motif}` : ""}`;
    case "plus_tard":
      return "Gardée pour plus tard";
    case "ignoree":
      return "Ignorée : restée sans décision";
    default:
      return null;
  }
}

export function PageOffre({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const requete = useQuery({
    queryKey: ["offre", id],
    queryFn: async () => {
      const { data, response } = await api.GET("/api/offres/{offre_id}", {
        params: { path: { offre_id: Number(id) } },
      });
      if (!response.ok) throw new Error("Offre inconnue ou pas encore évaluée.");
      return data as Fiche;
    },
    retry: false,
  });
  const [motif, setMotif] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);
  const [enCours, setEnCours] = useState(false);
  const gestes = useGestesDifferes({
    onEcrit: () => {
      setEnCours(false);
      void queryClient.invalidateQueries({ queryKey: ["offre", id] });
      void queryClient.invalidateQueries({ queryKey: ["tri"] });
    },
    onEchec: (_, e) => {
      setEnCours(false);
      setErreur(e.message);
    },
  });
  const fiche = requete.data;

  const titre = <h1 className="text-sm text-muted-foreground">{`Offre ${id}`}</h1>;
  if (!fiche) {
    return (
      <section className="p-6">
        {titre}
        {requete.isError && <p className="mt-2 text-muted-foreground">{requete.error.message}</p>}
      </section>
    );
  }

  const faire = (geste: Geste, m?: string) => {
    setErreur(null);
    setEnCours(true);
    gestes.lancer({ offre: fiche, geste, motif: m });
  };
  const demander = (geste: Geste) => (demandeUnMotif(fiche, geste) ? setMotif(true) : faire(geste));
  const decidee = fiche.decision === "ecartee" || fiche.decision === "postulee";
  const gestesPossibles = (["ecarter", "plus_tard", "postuler"] as const).filter(
    (g) => !(g === "plus_tard" && fiche.decision === "plus_tard"),
  );

  return (
    <section className="flex max-w-3xl flex-col gap-4 p-6">
      {titre}
      <EnTeteOffre offre={fiche} />
      {decision(fiche) && <p className="text-sm font-medium">{decision(fiche)}</p>}
      {!decidee && (
        <div className="flex gap-2">
          {gestesPossibles.map((geste) => (
            <button
              key={geste}
              type="button"
              disabled={enCours}
              className={cn(BOUTON, geste === "postuler" && "bg-primary text-primary-foreground")}
              onClick={() => demander(geste)}
            >
              {LIBELLES_GESTES[geste]}
            </button>
          ))}
        </div>
      )}
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      <AdequationDepliee adequation={fiche.adequation} />
      {fiche.url && (
        <a href={fiche.url} target="_blank" rel="noreferrer" className="text-sm text-primary underline">
          Voir l'annonce
        </a>
      )}
      {fiche.texte && (
        <section className="border-t border-border pt-4">
          <h3 className="mb-2 font-semibold">Annonce</h3>
          <p className="whitespace-pre-line text-sm">{fiche.texte}</p>
        </section>
      )}
      {motif && (
        <DialogueMotif
          offre={fiche}
          onRetour={() => setMotif(false)}
          onEcarter={(m) => {
            setMotif(false);
            faire("ecarter", m || undefined);
          }}
        />
      )}
      <ToastAnnuler
        attente={gestes.enAttente}
        onAnnuler={() => {
          gestes.annuler();
          setEnCours(false);
        }}
      />
    </section>
  );
}
