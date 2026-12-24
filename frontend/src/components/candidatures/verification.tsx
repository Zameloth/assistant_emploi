import { useMutation } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

/** Ce que la Relecture du Dossier (#60) et les Réponses du formulaire (#62) partagent : les
 * signalements de la Passe de vérification, chacun attendant un geste de l'utilisateur, et les
 * vérifications déterministes en échec. */

type Signalement = components["schemas"]["Relecture"]["signalements"][number];
export type Geste = NonNullable<Signalement["geste"]>;
type Rapport = NonNullable<components["schemas"]["Relecture"]["rapport"]>;
type Check = Rapport["checks"][number];

const GESTES: [Geste, string][] = [
  ["a_corriger", "À corriger"],
  ["faux_signalement", "Faux signalement"],
  ["fait_nouveau", "Fait nouveau"],
];

/** Une négation honnête n'est pas une faute à corriger : l'utilisateur l'assume, ce qui s'enregistre
 * comme le geste existant le plus proche (le signalement n'est pas à corriger). */
const GESTE_DE_NEGATION: [Geste, string][] = [["faux_signalement", "J'assume cette négation"]];

export const LIBELLES_CHECK: Record<Check["id"], string> = {
  compilation: "Compilation LaTeX",
  une_page: "Une page par document",
  macros_autorisees: "Macros autorisées",
  fiches_citees: "Fiches projet citées",
  termes_interdits: "Liste « pas d'expérience »",
  entreprise_poste: "Entreprise et poste",
  langue: "Langue de l'Offre",
  longueur_motivation: "Longueur de la motivation",
  tirets: "Tirets",
  listes: "Listes",
  conclusion: "Conclusion",
  longueur_reponse: "Longueur de la Réponse",
  jetons: "Jetons de pseudonymisation",
};

const LIBELLES_STATUT: Record<Signalement["statut"], string> = {
  etayee: "Étayée",
  non_etayee: "Non étayée",
  interdite: "Interdite",
  negation: "Négation honnête",
};

type Localisation = {
  document?: string | null;
  macro?: string | null;
  texte_libre?: string | null;
};

/** L'emplacement d'un constat : `lettre / motivation`, ou `lieuTexteLibre` (« Réponse : … »)
 * pour un texte libre dont le nom (`reponse_1`) ne dit rien à l'utilisateur, ou rien. */
function emplacement(
  { document, macro, texte_libre }: Localisation,
  lieuTexteLibre?: string,
): string | null {
  if (document === "texte_libre" && lieuTexteLibre) return lieuTexteLibre;
  const nom = macro ?? texte_libre;
  return document ? (nom ? `${document} / ${nom}` : document) : null;
}

const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";

/** Un signalement et ses trois gestes ; `enregistrer` envoie le geste, `apres` relit. */
export function LigneDeSignalement({
  signalement,
  modifiable,
  enregistrer,
  apres,
  lieuTexteLibre,
  suite,
}: {
  signalement: Signalement;
  modifiable: boolean;
  lieuTexteLibre?: string;
  /** Ce qui suit le signalement, sous ses gestes (la proposition d'un Fait nouveau). */
  suite?: ReactNode;
  enregistrer: (geste: Geste) => Promise<{ response: Response; error?: unknown }>;
  apres: () => Promise<unknown>;
}) {
  const [erreur, setErreur] = useState<string | null>(null);
  const negation = signalement.statut === "negation";
  const gestes = negation ? GESTE_DE_NEGATION : GESTES;
  const action = useMutation({
    mutationFn: async (geste: Geste) => {
      const { response, error } = await enregistrer(geste);
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: apres,
    onError: (e: Error) => setErreur(e.message),
  });
  return (
    <li
      role="group"
      aria-label={signalement.affirmation}
      className="rounded-md border border-border p-2"
    >
      <span
        className={cn(
          "text-xs font-medium uppercase",
          negation ? "text-amber-800" : "text-destructive",
        )}
      >
        {LIBELLES_STATUT[signalement.statut]}
      </span>
      {emplacement(signalement, lieuTexteLibre) && (
        <span className="block text-xs text-muted-foreground">
          {emplacement(signalement, lieuTexteLibre)}
        </span>
      )}
      <q className="block">{signalement.affirmation}</q>
      {signalement.motif && (
        <span className="block text-sm text-muted-foreground">{signalement.motif}</span>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        {gestes.map(([geste, libelle]) => (
          <button
            key={geste}
            type="button"
            aria-pressed={signalement.geste === geste}
            disabled={!modifiable || action.isPending}
            onClick={() => action.mutate(geste)}
            className={cn(
              BOUTON,
              signalement.geste === geste && "bg-primary text-primary-foreground",
            )}
          >
            {libelle}
          </button>
        ))}
      </div>
      {erreur && (
        <p role="alert" className="mt-2 text-sm text-destructive">
          {erreur}
        </p>
      )}
      {suite}
    </li>
  );
}

/** Les vérifications déterministes : « Toutes réussies », ou celles en échec et pourquoi. */
export function ChecksDuRapport({
  rapport,
  lieuTexteLibre,
}: {
  rapport: Rapport | null;
  lieuTexteLibre?: string;
}) {
  const enEchec = rapport?.checks.filter((c) => c.status !== "ok") ?? [];
  return (
    <div>
      <h4 className="text-sm font-semibold">Vérifications déterministes</h4>
      {rapport === null ? (
        <p className="text-sm text-muted-foreground">Pas encore faites.</p>
      ) : enEchec.length === 0 ? (
        <p className="text-sm">Toutes réussies.</p>
      ) : (
        <ul className="text-sm">
          {enEchec.map((c) => (
            <li key={c.id} className="text-destructive">
              {LIBELLES_CHECK[c.id]} : {c.status === "echec" ? "en échec" : "non évaluée"}
              {c.details.map((d, i) => (
                <span key={i} className="block text-muted-foreground">
                  {d.message}
                </span>
              ))}
            </li>
          ))}
        </ul>
      )}
      {rapport && rapport.avertissements.length > 0 && (
        <div>
          <h4 className="text-sm font-semibold">Avertissements</h4>
          <ul className="text-sm text-amber-800">
            {rapport.avertissements.map((a, i) => (
              <li key={i}>
                {emplacement(a, lieuTexteLibre) && (
                  <span className="mr-1 text-xs">{emplacement(a, lieuTexteLibre)}</span>
                )}
                {a.message}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
