import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Copy, X } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

type FormulaireLu = components["schemas"]["Formulaire"];
type Question = components["schemas"]["QuestionLue"];
type ChampsUsuels = FormulaireLu["champs_usuels"];

const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";
const BOUTON_PRINCIPAL = `${BOUTON} bg-primary text-primary-foreground hover:bg-primary/90`;
const CHAMP = "w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm";

const CHAMPS: [keyof ChampsUsuels, string][] = [
  ["prenom", "Prénom"],
  ["nom", "Nom"],
  ["email", "Email"],
  ["telephone", "Téléphone"],
  ["linkedin", "LinkedIn"],
  ["github", "GitHub"],
  ["ville", "Ville"],
  ["disponibilite", "Disponibilité"],
];

const LIBELLES_STATUT: Record<Question["statut"], string> = {
  a_generer: "En cours de rédaction",
  generee: "À valider",
  echec: "Échec de la rédaction",
  validee: "Validée",
};

/** Une action du formulaire : son erreur s'affiche, puis le formulaire se relit. */
function useAction<T>(
  dossier: string,
  appel: (variables: T) => Promise<{ response: Response; error?: unknown }>,
) {
  const queryClient = useQueryClient();
  const [erreur, setErreur] = useState<string | null>(null);
  const action = useMutation({
    mutationFn: async (variables: T) => {
      const { response, error } = await appel(variables);
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["formulaire", dossier] }),
    onError: (e: Error) => setErreur(e.message),
  });
  return { action, erreur };
}

function MessageDErreur({ message }: { message: string | null }) {
  return message ? (
    <p role="alert" className="mt-2 text-sm text-destructive">
      {message}
    </p>
  ) : null;
}

function Copier({ texte, libelle }: { texte: string; libelle: string }) {
  const [copie, setCopie] = useState(false);
  return (
    <button
      type="button"
      aria-label={libelle}
      onClick={async () => {
        await navigator.clipboard.writeText(texte);
        setCopie(true);
      }}
      className="shrink-0 rounded-md p-1.5 hover:bg-muted"
    >
      <Copy className={cn("size-4", copie && "text-primary")} aria-hidden />
    </button>
  );
}

function ChampsUsuelsDuProfil({ champs }: { champs: ChampsUsuels }) {
  return (
    <section aria-label="Champs usuels" className="mt-4">
      <h3 className="text-sm font-semibold">Champs usuels</h3>
      <dl className="mt-1 flex flex-col gap-1">
        {CHAMPS.map(([cle, libelle]) => {
          const valeur = champs[cle];
          return valeur ? (
            <div key={cle} className="flex items-center gap-2">
              <dt className="w-28 shrink-0 text-sm text-muted-foreground">{libelle}</dt>
              <dd className="min-w-0 flex-1 truncate text-sm">{valeur}</dd>
              <Copier texte={valeur} libelle={`Copier ${libelle}`} />
            </div>
          ) : null;
        })}
      </dl>
    </section>
  );
}

function Pretentions({ dossier, formulaire }: { dossier: string; formulaire: FormulaireLu }) {
  const { proposition, plancher, retenues, modifiees } = formulaire.pretentions;
  const [montant, setMontant] = useState(String(retenues));
  const { action, erreur } = useAction(dossier, (valeur: number | null) =>
    api.PUT("/api/candidatures/{dossier}/pretentions", {
      params: { path: { dossier } },
      body: { montant: valeur },
    }),
  );
  const saisi = Number(montant);
  return (
    <section aria-label="Prétentions" className="mt-4">
      <h3 className="text-sm font-semibold">Prétentions</h3>
      <div className="mt-1 flex items-center gap-2">
        <span className="text-sm font-medium">{retenues.toLocaleString("fr-FR")} € bruts/an</span>
        <Copier texte={String(retenues)} libelle="Copier Prétentions" />
      </div>
      <p className="text-sm text-muted-foreground">{proposition.justification}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <input
          type="number"
          aria-label="Prétentions retenues"
          value={montant}
          min={1}
          onChange={(e) => setMontant(e.target.value)}
          className={cn(CHAMP, "w-32")}
        />
        <button
          type="button"
          className={BOUTON}
          disabled={!(saisi > 0) || action.isPending}
          onClick={() => action.mutate(saisi)}
        >
          Retenir
        </button>
        {modifiees !== null && (
          <button
            type="button"
            className={BOUTON}
            disabled={action.isPending}
            onClick={() => {
              setMontant(String(proposition.montant));
              action.mutate(null);
            }}
          >
            Revenir à la proposition
          </button>
        )}
      </div>
      {saisi > 0 && saisi < plancher && (
        <p className="mt-1 text-sm text-amber-900">
          Sous le plancher ({plancher.toLocaleString("fr-FR")} €).
        </p>
      )}
      <MessageDErreur message={erreur} />
    </section>
  );
}

function LettreEnTexte({ lettre }: { lettre: string | null }) {
  return (
    <section aria-label="Lettre en texte" className="mt-4">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Lettre en texte</h3>
        {lettre && <Copier texte={lettre} libelle="Copier la lettre" />}
      </div>
      {lettre ? (
        <p className="mt-1 max-h-48 overflow-y-auto whitespace-pre-line rounded-md bg-muted/40 p-2 text-sm">
          {lettre}
        </p>
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">La lettre n'est pas encore écrite.</p>
      )}
    </section>
  );
}

function CarteQuestion({
  dossier,
  question,
  ouvert,
}: {
  dossier: string;
  question: Question;
  ouvert: boolean;
}) {
  const [texte, setTexte] = useState(question.reponse ?? "");
  const chemin = { dossier, question_id: question.id };
  const validation = useAction(dossier, (reponse: string) =>
    api.POST("/api/candidatures/{dossier}/questions/{question_id}/validation", {
      params: { path: chemin },
      body: { reponse },
    }),
  );
  const generation = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/questions/{question_id}/generation", {
      params: { path: chemin },
    }),
  );
  const retrait = useAction(dossier, () =>
    api.DELETE("/api/candidatures/{dossier}/questions/{question_id}", {
      params: { path: chemin },
    }),
  );
  const trop = question.limite !== null && texte.length > question.limite;
  const aRediger = question.statut === "a_generer";
  return (
    <article
      aria-label={question.question}
      className="rounded-lg border border-border p-3"
      data-question={question.id}
    >
      <div className="flex items-start justify-between gap-2">
        <h4 className="text-sm font-medium">{question.question}</h4>
        <span className="shrink-0 rounded-full bg-muted px-2 py-0.5 text-xs">
          {LIBELLES_STATUT[question.statut]}
        </span>
      </div>
      {question.erreur && <p className="mt-1 text-sm text-destructive">{question.erreur}</p>}
      {question.signalements.length > 0 && (
        <ul aria-label="Signalements" className="mt-2 flex flex-col gap-1">
          {question.signalements.map((s) => (
            <li key={s.id} className="rounded-md bg-amber-100 px-2 py-1 text-xs text-amber-900">
              « {s.affirmation} » : {s.motif}
            </li>
          ))}
        </ul>
      )}
      {!aRediger && question.statut !== "echec" && (
        <>
          <textarea
            aria-label="Réponse"
            value={texte}
            onChange={(e) => setTexte(e.target.value)}
            rows={5}
            className={cn(CHAMP, "mt-2")}
          />
          <p className={cn("text-xs", trop ? "text-destructive" : "text-muted-foreground")}>
            {question.limite !== null
              ? `${texte.length} / ${question.limite} caractères`
              : `${texte.length} caractères`}
          </p>
        </>
      )}
      {ouvert && (
        <div className="mt-2 flex flex-wrap gap-2">
          {!aRediger && question.statut !== "echec" && (
            <>
              <Copier texte={texte} libelle="Copier la Réponse" />
              <button
                type="button"
                className={BOUTON_PRINCIPAL}
                disabled={trop || !texte.trim() || validation.action.isPending}
                onClick={() => validation.action.mutate(texte)}
              >
                Valider
              </button>
            </>
          )}
          {!aRediger && (
            <button
              type="button"
              className={BOUTON}
              disabled={generation.action.isPending}
              onClick={() => generation.action.mutate(undefined)}
            >
              Régénérer
            </button>
          )}
          <button
            type="button"
            className={BOUTON}
            disabled={retrait.action.isPending}
            onClick={() => retrait.action.mutate(undefined)}
          >
            Retirer
          </button>
        </div>
      )}
      <MessageDErreur message={validation.erreur ?? generation.erreur ?? retrait.erreur} />
    </article>
  );
}

function NouvelleQuestion({ dossier }: { dossier: string }) {
  const [question, setQuestion] = useState("");
  const [limite, setLimite] = useState("");
  const { action, erreur } = useAction(dossier, (body: { question: string; limite: number | null }) =>
    api.POST("/api/candidatures/{dossier}/questions", { params: { path: { dossier } }, body }),
  );
  const lettreLongue = useAction(dossier, (valeur: number | null) =>
    api.POST("/api/candidatures/{dossier}/lettre-longue", {
      params: { path: { dossier } },
      body: { limite: valeur },
    }),
  );
  const soumettre = (e: FormEvent) => {
    e.preventDefault();
    action.mutate(
      { question: question.trim(), limite: limite ? Number(limite) : null },
      {
        onSuccess: () => {
          setQuestion("");
          setLimite("");
        },
      },
    );
  };
  return (
    <form aria-label="Nouvelle Question" onSubmit={soumettre} className="flex flex-col gap-2">
      <label className="text-sm">
        Question
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={2}
          className={cn(CHAMP, "mt-1")}
        />
      </label>
      <label className="text-sm">
        Limite de caractères
        <input
          type="number"
          min={1}
          value={limite}
          onChange={(e) => setLimite(e.target.value)}
          className={cn(CHAMP, "mt-1 w-32")}
        />
      </label>
      <div className="flex flex-wrap gap-2">
        <button
          type="submit"
          className={BOUTON_PRINCIPAL}
          disabled={!question.trim() || action.isPending}
        >
          Ajouter
        </button>
        <button
          type="button"
          className={BOUTON}
          disabled={lettreLongue.action.isPending}
          onClick={() => lettreLongue.action.mutate(limite ? Number(limite) : null)}
        >
          Demander la lettre longue
        </button>
      </div>
      <MessageDErreur message={erreur ?? lettreLongue.erreur} />
    </form>
  );
}

/** Ce qu'il faut pour remplir le formulaire de l'Offre : latéral sur PC, plein écran sur
 * téléphone. Se relit tant qu'une Réponse est en cours de rédaction. */
export function Formulaire({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  const lu = useQuery({
    queryKey: ["formulaire", dossier],
    queryFn: async () =>
      (
        await api.GET("/api/candidatures/{dossier}/formulaire", {
          params: { path: { dossier } },
        })
      ).data ?? null,
    refetchInterval: (query) =>
      query.state.data?.questions.some((q) => q.statut === "a_generer") ? 5000 : false,
  });
  const f = lu.data;
  return (
    <aside
      aria-label="Formulaire de candidature"
      className={cn(
        "overflow-y-auto bg-background p-4",
        surPc ? "sticky top-0 h-dvh w-[28rem] shrink-0 self-start border-l border-border" : "fixed inset-0 z-50",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Formulaire de candidature</h2>
          <Link
            to="/candidatures"
            search={{ dossier }}
            className="text-sm text-primary underline"
          >
            Retour à la Candidature
          </Link>
        </div>
        <Link
          to="/candidatures"
          search={{}}
          aria-label="Fermer"
          className="rounded-md p-1 hover:bg-muted"
        >
          <X className="size-5" aria-hidden />
        </Link>
      </div>
      {f && (
        <>
          <ChampsUsuelsDuProfil champs={f.champs_usuels} />
          <Pretentions dossier={dossier} formulaire={f} />
          <LettreEnTexte lettre={f.lettre_en_texte} />
          <section aria-label="Questions de formulaire" className="mt-4">
            <h3 className="text-sm font-semibold">Questions de formulaire</h3>
            {!f.ouvert && (
              <p className="mt-1 text-sm text-muted-foreground">
                La Candidature a atteint son Issue : la liste est close.
              </p>
            )}
            <div className="mt-2 flex flex-col gap-2">
              {f.questions.map((q) => (
                <CarteQuestion
                  key={`${q.id}-${q.statut}-${q.reponse ?? ""}`}
                  dossier={dossier}
                  question={q}
                  ouvert={f.ouvert}
                />
              ))}
            </div>
            {f.ouvert && (
              <div className="mt-3">
                <NouvelleQuestion dossier={dossier} />
              </div>
            )}
          </section>
        </>
      )}
    </aside>
  );
}
