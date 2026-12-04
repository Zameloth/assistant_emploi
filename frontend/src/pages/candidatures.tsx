import { useQuery } from "@tanstack/react-query";
import { Link, useSearch } from "@tanstack/react-router";
import { useState } from "react";
import { api } from "@/api/client";
import { NouvelleCandidature } from "@/components/candidatures/nouvelle";
import { Panneau } from "@/components/candidatures/panneau";
import {
  type Candidature,
  LIBELLES_ACTION,
} from "@/components/candidatures/libelles";
import { QUERY_PC } from "@/components/onglets";
import { cn } from "@/lib/utils";
import { useMediaQuery } from "@/hooks/use-media-query";

type Etat = Candidature["etat"];

const ISSUES: readonly Etat[] = [
  "abandonnee",
  "acceptee",
  "refusee",
  "declinee",
  "sans_reponse",
];

type Colonne = { nom: string; etats: readonly Etat[] };

/** Les colonnes du pipeline, dans l'ordre du cycle de vie ; toutes les Issues se rangent ensemble. */
const COLONNES: readonly Colonne[] = [
  { nom: "En préparation", etats: ["en_preparation"] },
  { nom: "Prête", etats: ["prete"] },
  { nom: "Envoyée", etats: ["envoyee"] },
  { nom: "En entretien", etats: ["en_entretien"] },
  { nom: "Offre reçue", etats: ["offre_recue"] },
  { nom: "Issues", etats: ISSUES },
];

function Carte({ candidature }: { candidature: Candidature }) {
  return (
    <li>
      <Link
        to="/candidatures"
        search={{ dossier: candidature.dossier }}
        className="block rounded-lg border border-border bg-background p-3 hover:bg-muted"
      >
        <span className="font-medium">{candidature.entreprise}</span>
        <span className="block text-sm text-muted-foreground">
          {candidature.intitule}
        </span>
        {candidature.actions_en_attente.length > 0 && (
          <span className="mt-2 flex flex-wrap gap-1">
            {candidature.actions_en_attente.map((a) => (
              <span
                key={a.id}
                data-testid="badge-action"
                className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary"
              >
                {LIBELLES_ACTION[a.type]}
              </span>
            ))}
          </span>
        )}
      </Link>
    </li>
  );
}

export function PageCandidatures() {
  const candidatures = useQuery({
    queryKey: ["candidatures"],
    queryFn: async () => (await api.GET("/api/candidatures")).data ?? [],
  });
  const { dossier } = useSearch({ strict: false }) as { dossier?: string };
  const surPc = useMediaQuery(QUERY_PC);
  const [nouvelle, setNouvelle] = useState(false);
  return (
    <div className="flex">
      <section className="min-w-0 flex-1 p-6">
        <div className="flex items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold">Candidatures</h1>
        <button
          type="button"
          onClick={() => setNouvelle(true)}
          className="rounded-md bg-primary px-3 py-1.5 text-sm text-primary-foreground hover:bg-primary/90"
        >
          Nouvelle Candidature
        </button>
      </div>
      {nouvelle && <NouvelleCandidature onFerme={() => setNouvelle(false)} />}
        <div className="mt-4 flex gap-3 overflow-x-auto" data-pipeline>
          {COLONNES.map(({ nom, etats }) => (
            <section
              key={nom}
              aria-label={nom}
              className={cn("rounded-lg bg-muted/40 p-2", surPc ? "min-w-0 flex-1" : "w-72 shrink-0")}
            >
              <h2 className="mb-2 text-sm font-semibold">{nom}</h2>
              <ul className="flex flex-col gap-2">
                {candidatures.data
                  ?.filter((c) => etats.includes(c.etat))
                  .map((c) => (
                    <Carte key={c.dossier} candidature={c} />
                  ))}
              </ul>
            </section>
          ))}
        </div>
      </section>
      {dossier && <Panneau dossier={dossier} surPc={surPc} />}
    </div>
  );
}
