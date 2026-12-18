import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

export type Offre = components["schemas"]["OffreDuTri"];
type Adequation = components["schemas"]["AdequationAffichee"];
type OffreResumee = Pick<Offre, "entreprise" | "titre" | "ville" | "texte">;
type Critere = Adequation["criteres"][number];

type Verdict = NonNullable<Adequation["verdict"]>;
type Appreciation = Exclude<Critere["appreciation"], number>;

/** Le Verdict : son libellé, sa couleur de texte et son fond de pastille (les classes sont écrites
 * en entier pour que Tailwind les voie). Un Verdict oublié est une erreur de type. */
const VERDICTS: Record<Verdict, { libelle: string; couleur: string; fond: string }> = {
  postuler: { libelle: "Postuler", couleur: "text-verdict-postuler", fond: "bg-verdict-postuler" },
  postuler_sous_condition: {
    libelle: "Postuler à condition que…",
    couleur: "text-verdict-condition",
    fond: "bg-verdict-condition",
  },
  passer: { libelle: "Passer", couleur: "text-verdict-passer", fond: "bg-verdict-passer" },
};

const APPRECIATIONS: Record<Appreciation, { libelle: string; couleur: string }> = {
  colle: { libelle: "Colle", couleur: "text-appreciation-colle" },
  inconnu: { libelle: "Inconnu", couleur: "text-appreciation-inconnu" },
  coince: { libelle: "Coince", couleur: "text-appreciation-coince" },
};

/** Le Verdict d'une Offre, sauf pour une Offre à l'aveugle : le montrer, ou le colorer, le trahirait. */
function verdictVisible(offre: {
  a_l_aveugle: boolean;
  adequation?: Pick<Adequation, "verdict"> | null;
}): (typeof VERDICTS)[Verdict] | undefined {
  const verdict = offre.adequation?.verdict;
  return offre.a_l_aveugle || !verdict ? undefined : VERDICTS[verdict];
}

/** La couleur du Verdict d'une Offre ; aucune pour une Offre à l'aveugle. */
export const couleurDuVerdict = (offre: Parameters<typeof verdictVisible>[0]) =>
  verdictVisible(offre)?.couleur;

/** Une pastille colorée du Verdict, avec son libellé pour les technologies d'assistance. */
export function PastilleVerdict({ offre }: { offre: Parameters<typeof verdictVisible>[0] }) {
  const verdict = verdictVisible(offre);
  if (!verdict) return null;
  return (
    <span
      role="img"
      aria-label={`Verdict : ${verdict.libelle}`}
      title={verdict.libelle}
      className={cn("mr-1.5 inline-block size-2 rounded-full align-middle", verdict.fond)}
    />
  );
}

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

function appreciation(valeur: Critere["appreciation"]): { libelle: string; couleur: string } {
  return typeof valeur === "number"
    ? { libelle: `${Math.round(valeur * 100)} %`, couleur: "text-muted-foreground" }
    : APPRECIATIONS[valeur];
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
  const verdict = verdictVisible({ a_l_aveugle: false, adequation });
  const couleur = verdict?.couleur;
  return (
    <div className="mt-3 flex flex-col gap-3">
      {adequation.verdict && (
        <p className="flex items-baseline gap-3">
          <span className={cn("text-3xl font-bold", couleur)} aria-label="Score">
            {adequation.score === null ? "–" : Math.round(adequation.score)}
          </span>
          <span className={cn("font-medium", couleur)}>{verdict?.libelle}</span>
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
              className={cn("ml-2 text-xs", appreciation(c.appreciation).couleur)}
            >
              {appreciation(c.appreciation).libelle}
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
