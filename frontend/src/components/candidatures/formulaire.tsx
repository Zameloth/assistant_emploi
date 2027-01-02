import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Copy, X } from "lucide-react";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { useNavigateur } from "@/lib/navigateur";
import { type Pont, usePont } from "@/lib/pont";
import { preRemplir as preRemplirParLExtension } from "@/lib/pre-remplir";
import { cn } from "@/lib/utils";
import { messageDErreur } from "./actions";
import { ChecksDuRapport, LigneDeSignalement } from "./verification";
import { VueLaterale } from "./vue-laterale";

/** Le nombre de caractères compté comme le back : le texte sans ses espaces de bord, en
 * points de code. */
const caracteres = (texte: string) => [...texte.trim()].length;

type FormulaireLu = components["schemas"]["Formulaire"];
type Question = components["schemas"]["QuestionLue"];
type QuestionAChoix = components["schemas"]["QuestionAChoixLue"];
type LecturePage = components["schemas"]["LecturePage"];
type EtatDuPreRemplissage = components["schemas"]["EtatDuPreRemplissage"];
type EtatChamp = EtatDuPreRemplissage["champs"][number]["etat"];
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
  ["mobilite", "Mobilité"],
];

const LIBELLES_STATUT: Record<Question["statut"], string> = {
  a_generer: "En cours de rédaction",
  a_verifier: "En cours de vérification",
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

function Copier({ texte, libelle, apres }: { texte: string; libelle: string; apres?: () => void }) {
  const [copie, setCopie] = useState(false);
  return (
    <button
      type="button"
      aria-label={libelle}
      onClick={async () => {
        await navigator.clipboard.writeText(texte);
        setCopie(true);
        apres?.();
      }}
      className="shrink-0 rounded-md p-1.5 hover:bg-muted"
    >
      <Copy className={cn("size-4", copie && "text-primary")} aria-hidden />
    </button>
  );
}

export function ChampsUsuelsDuProfil({ champs }: { champs: ChampsUsuels }) {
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

export function Pretentions({
  dossier,
  formulaire,
}: {
  dossier: string;
  formulaire: FormulaireLu;
}) {
  const { proposition, plancher, retenues, figees } = formulaire.pretentions;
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
        <Copier
          texte={String(retenues)}
          libelle="Copier Prétentions"
          // la première copie fige la proposition pour la Candidature
          apres={() => figees === null && action.mutate(retenues)}
        />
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
        {figees !== null && (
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

export function LettreEnTexte({ lettre }: { lettre: string | null }) {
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
  const queryClient = useQueryClient();
  const [texte, setTexte] = useState(question.reponse ?? "");
  const [retour, setRetour] = useState("");
  const chemin = { dossier, question_id: question.id };
  const validation = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/questions/{question_id}/validation", {
      params: { path: chemin },
    }),
  );
  const retouche = useAction(dossier, (reponse: string) =>
    api.PUT("/api/candidatures/{dossier}/questions/{question_id}/reponse", {
      params: { path: chemin },
      body: { reponse },
    }),
  );
  const generation = useAction(dossier, (valeur: string | null) =>
    api.POST("/api/candidatures/{dossier}/questions/{question_id}/generation", {
      params: { path: chemin },
      body: { retour: valeur },
    }),
  );
  const retrait = useAction(dossier, () =>
    api.DELETE("/api/candidatures/{dossier}/questions/{question_id}", {
      params: { path: chemin },
    }),
  );
  const longueur = caracteres(texte);
  const trop = question.limite !== null && longueur > question.limite;
  const enCours = question.statut === "a_generer" || question.statut === "a_verifier";
  const aUnTexte = question.reponse !== null && question.statut !== "echec";
  const lieu = `Réponse : ${question.question.length > 60 ? `${question.question.slice(0, 60)}…` : question.question}`;
  const retouchee = texte.trim() !== (question.reponse ?? "").trim();
  return (
    <article
      aria-label={question.question}
      className="rounded-lg border border-border p-3"
      data-question={question.id}
    >
      <div className="flex items-start justify-between gap-2">
        <h4 className="text-sm font-medium">{question.question}</h4>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <span className="rounded-full bg-muted px-2 py-0.5 text-xs">
            {LIBELLES_STATUT[question.statut]}
          </span>
          {question.obligatoire && (
            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
              Obligatoire
            </span>
          )}
        </div>
      </div>
      {question.erreur && <p className="mt-1 text-sm text-destructive">{question.erreur}</p>}
      {aUnTexte && !enCours && (
        <>
          <textarea
            aria-label="Réponse"
            value={texte}
            onChange={(e) => setTexte(e.target.value)}
            rows={5}
            disabled={!ouvert}
            className={cn(CHAMP, "mt-2")}
          />
          <p className={cn("text-xs", trop ? "text-destructive" : "text-muted-foreground")}>
            {question.limite !== null
              ? `${longueur} / ${question.limite} caractères`
              : `${longueur} caractères`}
          </p>
        </>
      )}
      {aUnTexte && !enCours && (
        <section aria-label="Vérification de la Réponse" className="mt-2 flex flex-col gap-2">
          {question.erreur_passe && (
            <p className="text-sm text-destructive">
              Passe de vérification en échec : {question.erreur_passe}
            </p>
          )}
          {question.signalements.length > 0 && (
            <ul className="flex flex-col gap-2">
              {question.signalements.map((s) => (
                <LigneDeSignalement
                  key={s.id}
                  signalement={s}
                  lieuTexteLibre={lieu}
                  modifiable={ouvert}
                  enregistrer={(geste) =>
                    api.PUT(
                      "/api/candidatures/{dossier}/questions/{question_id}/signalements/{affirmation_id}",
                      { params: { path: { ...chemin, affirmation_id: s.id } }, body: { geste } },
                    )
                  }
                  apres={() => queryClient.invalidateQueries({ queryKey: ["formulaire", dossier] })}
                />
              ))}
            </ul>
          )}
          <ChecksDuRapport rapport={question.rapport} lieuTexteLibre={lieu} />
          {question.statut === "generee" && !question.validable && (
            <ul aria-label="Avant de valider" className="text-sm text-amber-900">
              {question.motifs_de_refus.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}
        </section>
      )}
      {ouvert && (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {aUnTexte && !enCours && <Copier texte={texte.trim()} libelle="Copier la Réponse" />}
          {aUnTexte && !enCours && retouchee && (
            <button
              type="button"
              className={BOUTON_PRINCIPAL}
              disabled={trop || !texte.trim() || retouche.action.isPending}
              onClick={() => retouche.action.mutate(texte)}
            >
              Revérifier
            </button>
          )}
          {aUnTexte && !enCours && !retouchee && question.statut !== "validee" && (
            <button
              type="button"
              className={BOUTON_PRINCIPAL}
              disabled={!question.validable || validation.action.isPending}
              onClick={() => validation.action.mutate(undefined)}
            >
              Valider
            </button>
          )}
          <input
            aria-label="Retour pour la régénération"
            placeholder="Retour (facultatif)"
            value={retour}
            onChange={(e) => setRetour(e.target.value)}
            className={cn(CHAMP, "w-40 flex-1")}
          />
          <button
            type="button"
            className={BOUTON}
            disabled={generation.action.isPending}
            onClick={() => generation.action.mutate(retour.trim() || null)}
          >
            Régénérer
          </button>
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
      <MessageDErreur
        message={validation.erreur ?? retouche.erreur ?? generation.erreur ?? retrait.erreur}
      />
    </article>
  );
}

const SOURCES_DU_CHOIX: Record<
  NonNullable<QuestionAChoix["proposition"]["choix"]>["source"],
  string
> = { attentes: "Attentes", profil: "Profil", offre: "Offre" };

/** Une Question à choix (#119, #131) : l'option proposée à copier, ou pourquoi il n'y en a pas. Rien
 * n'est sélectionné dans la page. */
function CarteQuestionAChoix({ question }: { question: QuestionAChoix }) {
  const { choix, message } = question.proposition;
  return (
    <article aria-label={question.question} className="rounded-lg border border-border p-3">
      <div className="flex items-start justify-between gap-2">
        <h5 className="text-sm font-medium">{question.question}</h5>
        {question.obligatoire && (
          <span className="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">
            Obligatoire
          </span>
        )}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {question.options === null
          ? "Options non lues (menu fermé)"
          : `${question.multiple ? "Plusieurs options possibles" : "Options"} : ${question.options.join(" · ")}`}
      </p>
      {choix ? (
        <>
          <div className="mt-1 flex items-center gap-2">
            <p className="min-w-0 text-sm">
              Choix proposé : <span className="font-medium">{choix.option}</span>
            </p>
            <Copier texte={choix.option} libelle="Copier l'option" />
          </div>
          <p className="text-sm text-muted-foreground">
            {choix.justification} Source : {SOURCES_DU_CHOIX[choix.source]}.
          </p>
          {choix.doute && <p className="text-sm text-amber-900">À vérifier : {choix.doute}</p>}
        </>
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">{message}</p>
      )}
    </article>
  );
}

function NouvelleQuestion({ dossier }: { dossier: string }) {
  const [question, setQuestion] = useState("");
  const [limite, setLimite] = useState("");
  const { action, erreur } = useAction(
    dossier,
    (body: { question: string; limite: number | null }) =>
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

const hote = (url: string) => {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
};

/** Les cadres d'un autre site que l'extension n'a pas pu lire, et quoi faire. */
const cadresNonLus = (hotes: string[]) =>
  hotes.length > 0
    ? ` Cadre non lu : ${hotes.join(", ")}. S'il contient le formulaire, ouvrez-le dans son propre onglet ou, pour Greenhouse, Ashby et Lever, autorisez-le dans les réglages de l'extension.`
    : "";

/** Où en est la dernière « Lire cette page » : en cours, ce qu'elle a ajouté, ou son échec. */
function EtatDeLaLecture({ lecture }: { lecture: LecturePage }) {
  if (lecture.etat === "echec") {
    return (
      <p role="alert" className="text-sm text-destructive">
        {lecture.message ?? "La lecture de la page a échoué."}
      </p>
    );
  }
  let texte: string;
  if (lecture.etat === "demandee") {
    texte = "Lecture de la page du navigateur supervisé…";
  } else {
    const ajoutees = lecture.questions_ajoutees ?? 0;
    const trouvees = lecture.questions_trouvees ?? 0;
    const source = lecture.url ? ` depuis ${hote(lecture.url)}` : "";
    if (ajoutees > 0) {
      texte = `${ajoutees} Question${ajoutees > 1 ? "s" : ""} ajoutée${ajoutees > 1 ? "s" : ""}${source}.`;
    } else if (trouvees > 0) {
      texte = `Aucune nouvelle Question${source} : ${trouvees > 1 ? `les ${trouvees}` : "la seule"} de la page ${trouvees > 1 ? "sont" : "est"} déjà dans la liste.`;
    } else {
      texte = "";
    }
    if (lecture.message) texte = `${texte} ${lecture.message}`.trim();
    if (lecture.repli) texte = `${lecture.repli} ${texte}`.trim();
    texte = `${texte}${cadresNonLus(lecture.cadres_ignores)}`.trim();
  }
  return (
    <p role="status" className="text-sm text-muted-foreground">
      {texte}
    </p>
  );
}

/** « Lire cette page » : lit les Questions de l'onglet de la Candidature (à défaut, de l'onglet
 * actif) du navigateur supervisé, sans y cliquer ni rien y saisir, et les ajoute à la liste. Dans
 * le panneau de l'extension, c'est elle qui lit ; ailleurs, le `pilote`. */
function LireCettePage({ dossier, lecture }: { dossier: string; lecture: LecturePage | null }) {
  const pont = usePont();
  const { action, erreur } = useAction(dossier, async () => {
    const params = { path: { dossier } };
    if (pont === null) return api.POST("/api/candidatures/{dossier}/questions/lecture", { params });
    const body = await pont.lire(dossier);
    return api.POST("/api/candidatures/{dossier}/questions/page", { params, body });
  });
  return (
    <div className="mt-2 flex flex-col items-start gap-1">
      <button
        type="button"
        className={BOUTON}
        disabled={action.isPending}
        onClick={() => action.mutate(undefined)}
      >
        Lire cette page
      </button>
      {lecture && <EtatDeLaLecture lecture={lecture} />}
      <MessageDErreur message={erreur} />
    </div>
  );
}

/** « Enregistrer cette page » (#126) : range le DOM de l'onglet, lu par l'extension, dans le dossier
 * privé des instantanés de l'app, d'où s'écrivent les adaptateurs de pré-remplissage. */
function EnregistrerCettePage({ dossier, pont }: { dossier: string; pont: Pont }) {
  const enregistrer = useMutation({
    mutationFn: async () => {
      const { cadres, repli, cadres_ignores } = await pont.enregistrer(dossier);
      const { data, response, error } = await api.POST("/api/navigateur/instantanes", {
        body: { cadres },
      });
      if (!data) throw new Error(messageDErreur(response, error));
      const debut = repli ? `${repli} ` : "";
      return `${debut}Page enregistrée : ${data.instantane}.${cadresNonLus(cadres_ignores)}`;
    },
  });
  return (
    <div className="mt-2 flex flex-col items-start gap-1">
      <button
        type="button"
        className={BOUTON}
        disabled={enregistrer.isPending}
        onClick={() => enregistrer.mutate()}
      >
        Enregistrer cette page
      </button>
      {enregistrer.data && (
        <p role="status" className="text-sm break-words text-muted-foreground">
          {enregistrer.data}
        </p>
      )}
      <MessageDErreur message={enregistrer.error?.message ?? null} />
    </div>
  );
}

/** Les états d'un champ pré-rempli, avec la couleur du contour injecté dans la page. */
const ETATS_DES_CHAMPS: Record<EtatChamp, { libelle: string; couleur: string }> = {
  rempli: { libelle: "rempli", couleur: "bg-green-600" },
  a_verifier: { libelle: "à vérifier", couleur: "bg-amber-500" },
  obligatoire_non_rempli: { libelle: "obligatoire, à remplir", couleur: "bg-red-600" },
  deja_saisi: { libelle: "déjà saisi, laissé tel quel", couleur: "bg-blue-600" },
};

const pluriel = (n: number, mot: string) => `${n} ${mot}${n > 1 ? "s" : ""}`;

/** Où en est le dernier « Pré-remplir » : en cours, son échec, ou l'état de chaque champ. */
function ResumeDuPreRemplissage({ pre }: { pre: EtatDuPreRemplissage }) {
  if (pre.etat === "echec") {
    return (
      <p role="alert" className="text-sm text-destructive">
        {pre.message ?? "Le pré-remplissage a échoué."}
      </p>
    );
  }
  if (pre.etat === "demande") {
    return (
      <p role="status" className="text-sm text-muted-foreground">
        Pré-remplissage de la page du navigateur supervisé…
      </p>
    );
  }
  const compte = (etat: EtatChamp) => pre.champs.filter((c) => c.etat === etat).length;
  const source = pre.url ? ` sur ${hote(pre.url)}` : "";
  let resume = `Pré-rempli${source} : ${pluriel(compte("rempli"), "rempli")}, ${compte("a_verifier")} à vérifier, ${pluriel(compte("obligatoire_non_rempli"), "obligatoire")} à remplir. Relisez, puis soumettez vous-même.`;
  if (pre.repli) resume = `${pre.repli} ${resume}`;
  return (
    <>
      <p role="status" className="text-sm text-muted-foreground">
        {resume}
      </p>
      {pre.champs.length > 0 && (
        <ul aria-label="État des champs" className="flex flex-col gap-0.5 text-sm">
          {pre.champs.map((c) => (
            <li key={c.index} className="flex items-center gap-2">
              <span
                aria-hidden
                className={cn("size-2.5 shrink-0 rounded-full", ETATS_DES_CHAMPS[c.etat].couleur)}
              />
              <span>
                {c.libelle || "(champ sans libellé)"} : {ETATS_DES_CHAMPS[c.etat].libelle}
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** « Pré-remplir » (#95) : remplit le formulaire de l'onglet de la Candidature (à défaut, de
 * l'onglet actif) avec le Dossier, sans jamais le soumettre ; chaque champ est entouré dans la page
 * selon son état. L'utilisateur relit et soumet lui-même. Dans le panneau de l'extension, c'est elle
 * qui remplit (#127) ; ailleurs, le `pilote`. */
export function PreRemplir({
  dossier,
  pre,
}: {
  dossier: string;
  pre: EtatDuPreRemplissage | null;
}) {
  const pont = usePont();
  const queryClient = useQueryClient();
  const remplir = useMutation({
    mutationFn: async () => {
      if (pont !== null) return preRemplirParLExtension(pont, dossier);
      const { response, error } = await api.POST("/api/candidatures/{dossier}/pre-remplissage", {
        params: { path: { dossier } },
      });
      if (!response.ok) throw new Error(messageDErreur(response, error));
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["formulaire", dossier] }),
  });
  // Un ordre au `pilote` resté en attente ne retient pas l'extension.
  const enAttente = pont === null && pre?.etat === "demande";
  return (
    <div role="group" aria-label="Pré-remplissage" className="mt-2 flex flex-col items-start gap-1">
      <button
        type="button"
        className={BOUTON}
        disabled={remplir.isPending || enAttente}
        onClick={() => remplir.mutate()}
      >
        Pré-remplir
      </button>
      {pre && <ResumeDuPreRemplissage pre={pre} />}
      <MessageDErreur message={remplir.error?.message ?? null} />
    </div>
  );
}

/** Le formulaire lu de l'API ; relu tant qu'une Réponse est en cours de rédaction, ou qu'une
 * lecture ou un pré-remplissage de la page est en cours. */
export function useFormulaire(dossier: string, actif = true) {
  return useQuery({
    queryKey: ["formulaire", dossier],
    enabled: actif,
    queryFn: async () =>
      (
        await api.GET("/api/candidatures/{dossier}/formulaire", {
          params: { path: { dossier } },
        })
      ).data ?? null,
    refetchInterval: (query) => {
      const f = query.state.data;
      if (f?.lecture_page?.etat === "demandee" || f?.pre_remplissage?.etat === "demande") {
        return 2000;
      }
      return f?.questions.some((q) => q.statut === "a_generer" || q.statut === "a_verifier") ||
        f?.questions_a_choix.some((q) => q.en_cours)
        ? 5000
        : false;
    },
  });
}

/** Les Questions de formulaire et leurs Réponses, puis l'ajout d'une Question (rédaction,
 * Passe de vérification, relecture rapide, puis validation qui commite `reponses.md`). */
export function QuestionsDeFormulaire({
  dossier,
  formulaire: f,
  preRemplir = false,
}: {
  dossier: string;
  formulaire: FormulaireLu;
  /** Montre « Pré-remplir » à côté de « Lire cette page » (la vue Envoi le met ailleurs). */
  preRemplir?: boolean;
}) {
  const pont = usePont();
  return (
    <section aria-label="Questions de formulaire" className="mt-4">
      <h3 className="text-sm font-semibold">Questions de formulaire</h3>
      {f.ouvert && <LireCettePage dossier={dossier} lecture={f.lecture_page} />}
      {f.ouvert && pont && <EnregistrerCettePage dossier={dossier} pont={pont} />}
      {f.ouvert && preRemplir && <PreRemplir dossier={dossier} pre={f.pre_remplissage} />}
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
      {f.questions_a_choix.length > 0 && (
        <section aria-label="Questions à choix" className="mt-3 flex flex-col gap-2">
          <h4 className="text-sm font-semibold">Questions à choix</h4>
          {f.questions_a_choix.map((q) => (
            <CarteQuestionAChoix key={q.id} question={q} />
          ))}
        </section>
      )}
      {f.ouvert && (
        <div className="mt-3">
          <NouvelleQuestion dossier={dossier} />
        </div>
      )}
    </section>
  );
}

/** Ce qu'il faut pour remplir le formulaire de l'Offre : latéral sur PC, plein écran sur
 * téléphone. Sur PC, avec Neko configuré, un écran partagé : Neko dans une iframe, le Dossier
 * à côté. */
export function Formulaire({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  // Neko n'a sa place ni sur téléphone, où il s'ouvre dans son propre onglet, ni dans le panneau de
  // l'extension.
  const nekoPossible = usePont() === null && surPc;
  const neko = useNavigateur(nekoPossible).data?.url;
  const vue = <VueFormulaire dossier={dossier} surPc={surPc} />;
  if (!nekoPossible || !neko) return vue;
  return (
    <div className="fixed inset-0 z-50 flex bg-background">
      <iframe
        title="Navigateur supervisé"
        src={neko}
        allow="autoplay; fullscreen; clipboard-read; clipboard-write"
        className="h-dvh min-w-0 flex-1 border-0"
      />
      {vue}
    </div>
  );
}

function VueFormulaire({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  const f = useFormulaire(dossier).data;
  return (
    <VueLaterale aria-label="Formulaire de candidature" surPc={surPc}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Formulaire de candidature</h2>
          <Link to="/candidatures" search={{ dossier }} className="text-sm text-primary underline">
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
          <QuestionsDeFormulaire dossier={dossier} formulaire={f} preRemplir />
        </>
      )}
    </VueLaterale>
  );
}
