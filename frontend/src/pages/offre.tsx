import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { sansTexteALAveugle } from "@/components/tri/a-l-aveugle";
import { AdequationDepliee, EnTeteOffre, TexteDeLOffre } from "@/components/tri/adequation";
import {
  BoutonsGestes,
  DialogueMotif,
  demandeUnMotif,
  type Geste,
  type GesteEnAttente,
  LIBELLES_MOTIFS,
  type Motif,
  ToastAnnuler,
  useGestesDifferes,
  ecrireGeste,
} from "@/components/tri/gestes";
import { messageDErreur } from "@/components/candidatures/actions";
import { LIBELLES_DECISION } from "@/lib/libelles-suivi";
import { useOuverture } from "@/lib/ouverture";

type Fiche = components["schemas"]["FicheAffichee"];

const ETATS_ADEQUATION: Record<Exclude<Fiche["etat_adequation"], "terminee">, string> = {
  en_cours: "Adéquation en cours",
  absente: "Pas encore évaluée",
};

function decision(fiche: Fiche): string | null {
  if (!fiche.decision) return null;
  const libelle = LIBELLES_DECISION[fiche.decision];
  if (fiche.decision !== "ecartee") return libelle;
  const label = fiche.label;
  const motif = label?.motif && label.motif !== "autre" ? LIBELLES_MOTIFS[label.motif] : null;
  return [libelle, motif, label?.note].filter(Boolean).join(" · ");
}

export function PageOffre({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const requete = useQuery({
    queryKey: ["offre", id],
    queryFn: async () => {
      const { data, response } = await api.GET("/api/offres/{offre_id}", {
        params: { path: { offre_id: Number(id) } },
      });
      if (response.status === 404)
        // Un ancien lien, d'une notification par exemple : l'Offre absorbée n'a plus de fiche (#153).
        throw new Error(
          "Offre inconnue. Elle a peut-être été fusionnée avec l'Offre de l'entreprise.",
        );
      if (!response.ok) throw new Error(messageDErreur(response));
      return data as Fiche;
    },
    retry: false,
  });
  const ouverture = useOuverture(Number(id));
  const [motifPour, setMotifPour] = useState<{ suspendu?: GesteEnAttente } | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const [enCours, setEnCours] = useState(false);
  const gestes = useGestesDifferes({
    ecrire: ecrireGeste,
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
  const retirer = useMutation({
    mutationFn: async () => {
      const { error, response } = await api.POST(
        "/api/offres/{offre_id}/retirer-des-entreprises-cibles",
        { params: { path: { offre_id: Number(id) } } },
      );
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["offre", id] }),
    onError: (e: Error) => setErreur(e.message),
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

  const faire = (geste: Geste, motif?: Motif) => {
    setErreur(null);
    setEnCours(true);
    gestes.lancer({ offre: fiche, geste, motif });
  };
  const demander = (geste: Geste) =>
    demandeUnMotif(fiche.adequation?.verdict ?? null, geste) ? setMotifPour({}) : faire(geste);
  const decidee = fiche.decision === "ecartee" || fiche.decision === "postulee";
  const gestesPossibles = (["ecarter", "plus_tard", "postuler"] as const).filter(
    (g) => !(g === "plus_tard" && fiche.decision === "plus_tard"),
  );

  return (
    <section className="flex max-w-3xl flex-col gap-4 p-6">
      {titre}
      <EnTeteOffre
        offre={fiche}
        alerte={(!fiche.a_l_aveugle && fiche.adequation?.alerte_immediate) || false}
      />
      {decision(fiche) && <p className="text-sm font-medium">{decision(fiche)}</p>}
      {fiche.dossier ? (
        <Link
          to="/candidatures"
          search={{ dossier: fiche.dossier }}
          className="text-sm text-primary underline"
        >
          Voir la Candidature
        </Link>
      ) : fiche.a_l_aveugle ? (
        <p className="text-sm">
          {sansTexteALAveugle(fiche)
            ? "Cette Offre attend votre Label, mais n'a aucun texte : à lire d'abord."
            : "Cette Offre attend votre Label : go ou no-go d'abord, avant tout score."}{" "}
          <Link to="/tri" className="text-primary underline">
            {sansTexteALAveugle(fiche) ? "La retrouver au Tri" : "Donner mon Label au Tri"}
          </Link>
        </p>
      ) : (
        !decidee && (
          <BoutonsGestes gestes={gestesPossibles} desactives={enCours} onGeste={demander} />
        )
      )}
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      {fiche.adequation && !fiche.a_l_aveugle ? (
        <AdequationDepliee adequation={fiche.adequation} />
      ) : (
        !fiche.a_l_aveugle &&
        fiche.etat_adequation !== "terminee" && (
          <p className="text-sm text-muted-foreground">{ETATS_ADEQUATION[fiche.etat_adequation]}</p>
        )
      )}
      {fiche.entreprise_cible && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          {`${fiche.entreprise_cible} est une Entreprise cible.`}
          <button
            type="button"
            className="rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50"
            disabled={retirer.isPending}
            onClick={() => retirer.mutate()}
          >
            Retirer des Entreprises cibles
          </button>
        </p>
      )}
      {fiche.url && (
        <a
          {...ouverture}
          href={fiche.url}
          target="_blank"
          rel="noreferrer"
          className="text-sm text-primary underline"
        >
          Voir l'Offre en ligne
        </a>
      )}
      <TexteDeLOffre offre={fiche} />
      {motifPour && (
        <DialogueMotif
          offre={fiche}
          conseillee={fiche.adequation?.verdict === "postuler"}
          onRetour={() => {
            if (motifPour.suspendu) gestes.lancer(motifPour.suspendu);
            setMotifPour(null);
          }}
          onEcarter={(motif) => {
            const { suspendu } = motifPour;
            setMotifPour(null);
            if (suspendu) gestes.lancer({ ...suspendu, motif });
            else faire("ecarter", motif);
          }}
        />
      )}
      <ToastAnnuler
        attente={gestes.enAttente}
        onAnnuler={() => {
          gestes.annuler();
          setEnCours(false);
        }}
        onAjouterMotif={() => {
          const suspendu = gestes.suspendre();
          if (suspendu) setMotifPour({ suspendu });
        }}
      />
    </section>
  );
}
