import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

/** Ce que la Relecture du Dossier (#60) et les Réponses du formulaire (#62) partagent : les
 * signalements de la Passe de vérification, chacun attendant un geste de Théo, et les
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
};

const LIBELLES_STATUT: Record<Signalement["statut"], string> = {
  etayee: "Étayée",
  non_etayee: "Non étayée",
  interdite: "Interdite",
  negation: "Négation honnête",
};

type Localisation = { document?: string | null; macro?: string | null; texte_libre?: string | null };

/** L'emplacement d'un constat : `lettre / motivation`, `texte_libre / reponse_1`, ou rien. */
function emplacement({ document, macro, texte_libre }: Localisation): string | null {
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
}: {
  signalement: Signalement;
  modifiable: boolean;
  enregistrer: (geste: Geste) => Promise<{ response: Response; error?: unknown }>;
  apres: () => Promise<unknown>;
}) {
  const [erreur, setErreur] = useState<string | null>(null);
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
      <span className="text-xs font-medium uppercase text-destructive">
        {LIBELLES_STATUT[signalement.statut]}
      </span>
      {emplacement(signalement) && (
        <span className="block text-xs text-muted-foreground">{emplacement(signalement)}</span>
      )}
      <q className="block">{signalement.affirmation}</q>
      {signalement.motif && (
        <span className="block text-sm text-muted-foreground">{signalement.motif}</span>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        {GESTES.map(([geste, libelle]) => (
          <button
            key={geste}
            type="button"
            aria-pressed={signalement.geste === geste}
            disabled={!modifiable || action.isPending}
            onClick={() => action.mutate(geste)}
            className={cn(BOUTON, signalement.geste === geste && "bg-primary text-primary-foreground")}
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
    </li>
  );
}

/** Les vérifications déterministes : « Toutes réussies », ou celles en échec et pourquoi. */
export function ChecksDuRapport({ rapport }: { rapport: Rapport | null }) {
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
                {emplacement(a) && <span className="mr-1 text-xs">{emplacement(a)}</span>}
                {a.message}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
