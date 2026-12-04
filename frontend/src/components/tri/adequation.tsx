import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

export type Offre = components["schemas"]["OffreDuTri"];
type Adequation = components["schemas"]["AdequationAffichee"];
type OffreResumee = Pick<Offre, "entreprise" | "titre" | "ville" | "texte">;
type Critere = Adequation["criteres"][number];

const VERDICTS: Record<NonNullable<Adequation["verdict"]>, string> = {
  postuler: "Postuler",
  postuler_sous_condition: "Postuler à condition que…",
  passer: "Passer",
};

const CRITERES: Record<string, string> = {
  nature_technique: "Nature technique",
  ambition: "Ambition",
  stack: "Stack",
  seniorite: "Séniorité",
  type_employeur: "Type d'employeur",
  trajet: "Trajet",
  contrat: "Contrat",
  langue: "Langue",
};

const APPRECIATIONS = { colle: "Colle", inconnu: "Inconnu", coince: "Coince" } as const;

function appreciation(valeur: Critere["appreciation"]): string {
  return typeof valeur === "number" ? `${Math.round(valeur * 100)} %` : APPRECIATIONS[valeur];
}

/** L'en-tête d'une Offre : entreprise, intitulé, lieu, et le badge d'Alerte immédiate. */
export function EnTeteOffre({ offre, alerte }: { offre: OffreResumee; alerte: boolean }) {
  return (
    <header>
      {alerte && (
        <span className="mb-1 inline-block rounded bg-primary px-2 py-0.5 text-xs font-medium text-primary-foreground">
          Alerte immédiate
        </span>
      )}
      <h2 className="text-xl font-semibold">{offre.entreprise}</h2>
      <p className="text-muted-foreground">
        {offre.titre}
        {offre.ville ? ` · ${offre.ville}` : ""}
      </p>
    </header>
  );
}

/** L'Adéquation dépliée : score, Verdict, synthèse, critères et leurs citations. */
export function AdequationDepliee({ adequation }: { adequation: Adequation }) {
  return (
    <div className="mt-3 flex flex-col gap-3">
      {adequation.verdict && (
        <p className="flex items-baseline gap-3">
          <span className="text-3xl font-bold" aria-label="Score">
            {adequation.score === null ? "–" : Math.round(adequation.score)}
          </span>
          <span className="font-medium">{VERDICTS[adequation.verdict]}</span>
        </p>
      )}
      {adequation.condition && <p className="text-sm">Condition : {adequation.condition}</p>}
      {adequation.synthese && <p className="text-sm">{adequation.synthese}</p>}
      {adequation.eliminations.length > 0 && (
        <p className="text-sm">Éliminée : {adequation.eliminations.join(", ")}</p>
      )}
      <ul className="flex flex-col gap-2">
        {adequation.criteres.map((c) => (
          <li key={c.critere} className="rounded-md border border-border p-2 text-sm">
            <span className="font-medium">{CRITERES[c.critere] ?? c.critere}</span>
            <span
              className={cn(
                "ml-2 text-xs",
                c.appreciation === "coince" ? "text-destructive" : "text-muted-foreground",
              )}
            >
              {appreciation(c.appreciation)}
            </span>
            <p className="mt-1">{c.justification}</p>
            {[...c.citations_offre, ...c.citations_fiches_projet.map((f) => f.extrait)].map(
              (citation) => (
                <blockquote key={citation} className="mt-1 border-l-2 border-border pl-2 italic">
                  « {citation} »
                </blockquote>
              ),
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Le texte complet de l'Offre, tel que ses Sources l'ont donné. */
export function TexteDeLOffre({ offre }: { offre: OffreResumee }) {
  if (!offre.texte) return null;
  return (
    <section className="mt-4 border-t border-border pt-4">
      <h3 className="mb-2 font-semibold">Texte de l'Offre</h3>
      <p className="whitespace-pre-line text-sm">{offre.texte}</p>
    </section>
  );
}
