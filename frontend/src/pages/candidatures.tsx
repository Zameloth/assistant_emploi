import { useQuery } from "@tanstack/react-query";
import { Link, useSearch } from "@tanstack/react-router";
import { useState } from "react";
import { api } from "@/api/client";
import { type Candidature, LIBELLES_ETAT } from "@/components/candidatures/libelles";
import { Envoi } from "@/components/candidatures/envoi";
import { Formulaire } from "@/components/candidatures/formulaire";
import { NouvelleCandidature } from "@/components/candidatures/nouvelle";
import { Panneau } from "@/components/candidatures/panneau";
import { Provenance } from "@/components/candidatures/provenance";
import { Relecture } from "@/components/candidatures/relecture";
import { QUERY_PC } from "@/components/onglets";
import { useMediaQuery } from "@/hooks/use-media-query";
import { LIBELLES_SUGGESTION } from "@/lib/libelles-suivi";
import { cn } from "@/lib/utils";

type Etat = Candidature["etat"];

const COLONNES = [
  "En préparation",
  "Prête",
  "Envoyée",
  "En entretien",
  "Offre reçue",
  "Issues",
] as const;
type Colonne = (typeof COLONNES)[number];
const COLONNE_DES_ISSUES = "Issues" satisfies Colonne;

/** La colonne de chaque état, dans l'ordre du cycle de vie ; toutes les Issues se rangent
 * ensemble. Un état oublié est une erreur de type. */
const COLONNE_DE = {
  en_preparation: "En préparation",
  prete: "Prête",
  envoyee: "Envoyée",
  en_entretien: "En entretien",
  offre_recue: "Offre reçue",
  abandonnee: COLONNE_DES_ISSUES,
  acceptee: COLONNE_DES_ISSUES,
  refusee: COLONNE_DES_ISSUES,
  declinee: COLONNE_DES_ISSUES,
  sans_reponse: COLONNE_DES_ISSUES,
} as const satisfies Record<Etat, Colonne>;

/** Les états qui rangent leur Candidature dans la colonne des Issues. */
type Issue = {
  [E in Etat]: (typeof COLONNE_DE)[E] extends typeof COLONNE_DES_ISSUES ? E : never;
}[Etat];

const ETATS_A_ACTION: Etat[] = ["prete", "en_entretien", "offre_recue"];

/** Une carte demande une action : un Dossier à relire, une Suggestion en attente, ou un état
 * qui attend l'utilisateur (« prête » à envoyer, « en entretien », « offre reçue »). */
const demandeUneAction = (c: Candidature) =>
  c.a_relire || c.suggestions_en_attente.length > 0 || ETATS_A_ACTION.includes(c.etat);

/** Le rang de chaque Issue, qui départage leurs comptes à égalité. Une Issue oubliée est une
 * erreur de type. */
const RANG_DES_ISSUES = {
  abandonnee: 0,
  acceptee: 1,
  refusee: 2,
  declinee: 3,
  sans_reponse: 4,
} satisfies Record<Issue, number>;
const ISSUES = (Object.keys(RANG_DES_ISSUES) as Issue[]).sort(
  (a, b) => RANG_DES_ISSUES[a] - RANG_DES_ISSUES[b],
);
const estUneIssue = (etat: Etat): etat is Issue => COLONNE_DE[etat] === COLONNE_DES_ISSUES;

function Carte({ candidature }: { candidature: Candidature }) {
  return (
    <li>
      <Link
        to="/candidatures"
        search={{
          dossier: candidature.dossier,
          // l'action en attente : relire le Dossier, ou l'envoyer une fois « prête »
          ...(candidature.a_relire
            ? { vue: "relecture" as const }
            : candidature.etat === "prete"
              ? { vue: "envoi" as const }
              : {}),
        }}
        className="block rounded-lg border border-border bg-background p-3 hover:bg-muted"
      >
        <span className="font-medium">{candidature.entreprise}</span>
        <span className="block text-sm text-muted-foreground">{candidature.intitule}</span>
        <Provenance candidature={candidature} />
        {estUneIssue(candidature.etat) && (
          <span className="mt-1 block text-xs font-medium">{LIBELLES_ETAT[candidature.etat]}</span>
        )}
        {candidature.a_relire && (
          <span
            role="note"
            aria-label="Dossier prêt à relire"
            className="mt-2 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900"
          >
            À relire
          </span>
        )}
        {candidature.suggestions_en_attente.length > 0 && (
          <span className="mt-2 flex flex-wrap gap-1">
            {candidature.suggestions_en_attente.map((s) => {
              const libelle = LIBELLES_SUGGESTION[s.type];
              return (
                <span
                  key={s.id}
                  role="note"
                  aria-label={`Suggestion en attente : ${libelle}`}
                  className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary"
                >
                  {libelle}
                </span>
              );
            })}
          </span>
        )}
      </Link>
    </li>
  );
}

/** Un repli dépliable : son bouton (« N sans action », « Refusée (2) »…) et, ouvert, ses cartes. */
function Repli({ libelle, cartes }: { libelle: string; cartes: Candidature[] }) {
  const [depliee, setDepliee] = useState(false);
  return (
    <>
      <button
        type="button"
        aria-expanded={depliee}
        onClick={() => setDepliee(!depliee)}
        className="mt-2 w-full rounded-md px-2 py-1 text-left text-sm text-muted-foreground hover:bg-muted"
      >
        {libelle}
      </button>
      {depliee && (
        <ul className="mt-2 flex flex-col gap-2">
          {cartes.map((c) => (
            <Carte key={c.dossier} candidature={c} />
          ))}
        </ul>
      )}
    </>
  );
}

/** Les Issues sans action, regroupées par issue, la plus nombreuse d'abord (à égalité, dans
 * l'ordre de `ISSUES`). */
function parIssue(cartes: Candidature[]): [Etat, Candidature[]][] {
  return ISSUES.map((etat): [Etat, Candidature[]] => [etat, cartes.filter((c) => c.etat === etat)])
    .filter(([, groupe]) => groupe.length > 0)
    .sort((a, b) => b[1].length - a[1].length);
}

/** Les cartes d'une colonne : celles qui demandent une action restent affichées ; les autres se
 * replient en « N sans action » (dans Issues : un compte par issue). */
function CartesDeColonne({ nom, cartes }: { nom: Colonne; cartes: Candidature[] }) {
  const aAction: Candidature[] = [];
  const sansAction: Candidature[] = [];
  for (const c of cartes) (demandeUneAction(c) ? aAction : sansAction).push(c);
  return (
    <>
      <ul className="flex flex-col gap-2">
        {aAction.map((c) => (
          <Carte key={c.dossier} candidature={c} />
        ))}
      </ul>
      {nom === COLONNE_DES_ISSUES
        ? parIssue(sansAction).map(([etat, groupe]) => (
            <Repli
              key={etat}
              libelle={`${LIBELLES_ETAT[etat]} (${groupe.length})`}
              cartes={groupe}
            />
          ))
        : sansAction.length > 0 && (
            <Repli libelle={`${sansAction.length} sans action`} cartes={sansAction} />
          )}
    </>
  );
}

export function PageCandidatures() {
  const candidatures = useQuery({
    queryKey: ["candidatures"],
    queryFn: async () => (await api.GET("/api/candidatures")).data ?? [],
  });
  const { dossier, vue } = useSearch({ from: "/candidatures" });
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
          {COLONNES.map((nom) => {
            const cartes = (candidatures.data ?? []).filter((c) => COLONNE_DE[c.etat] === nom);
            return (
              <section
                key={nom}
                aria-label={nom}
                // Largeur minimale lisible : l'écran qui manque de place fait défiler, sur PC aussi.
                className={cn(
                  "rounded-lg bg-muted/40 p-2",
                  surPc ? "min-w-44 flex-1" : "w-72 shrink-0",
                )}
              >
                <h2 className="mb-2 text-sm font-semibold">{`${nom} (${cartes.length})`}</h2>
                <CartesDeColonne nom={nom} cartes={cartes} />
              </section>
            );
          })}
        </div>
      </section>
      {/* `key` : le panneau de l'extension passe d'une Candidature à l'autre sans quitter la vue ;
          ni saisie ni geste en cours ne doit passer de l'une à l'autre. */}
      {dossier &&
        (vue === "relecture" ? (
          <Relecture key={dossier} dossier={dossier} surPc={surPc} />
        ) : vue === "formulaire" ? (
          <Formulaire key={dossier} dossier={dossier} surPc={surPc} />
        ) : vue === "envoi" ? (
          <Envoi key={dossier} dossier={dossier} surPc={surPc} />
        ) : (
          <Panneau key={dossier} dossier={dossier} surPc={surPc} />
        ))}
    </div>
  );
}
