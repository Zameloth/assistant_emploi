import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { X } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";

type RelectureLue = components["schemas"]["Relecture"];
type Signalement = RelectureLue["signalements"][number];
type Geste = NonNullable<Signalement["geste"]>;
type Check = NonNullable<RelectureLue["rapport"]>["checks"][number];
type Decision = "acceptee" | "refusee";

const GESTES: [Geste, string][] = [
  ["a_corriger", "À corriger"],
  ["faux_signalement", "Faux signalement"],
  ["fait_nouveau", "Fait nouveau"],
];

const LIBELLES_CHECK: Record<Check["id"], string> = {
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
};

const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";
const BOUTON_PRINCIPAL = `${BOUTON} bg-primary text-primary-foreground hover:bg-primary/90`;

/** Une action de la Relecture : son erreur s'affiche, puis la Relecture et le pipeline se
 * relisent. */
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
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: ["relecture", dossier] }),
        queryClient.invalidateQueries({ queryKey: ["candidatures"] }),
      ]),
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

function Pdf({ dossier, pdf }: { dossier: string; pdf: RelectureLue["pdf"] }) {
  const [onglet, setOnglet] = useState<"cv" | "lettre">("cv");
  const titre = onglet === "cv" ? "PDF du CV" : "PDF de la lettre";
  return (
    <section aria-label="PDF compilés" className="flex min-h-[70dvh] flex-col">
      <div role="tablist" aria-label="Documents" className="flex gap-1">
        {(
          [
            ["cv", "CV"],
            ["lettre", "Lettre"],
          ] as const
        ).map(([document, libelle]) => (
          <button
            key={document}
            type="button"
            role="tab"
            aria-selected={onglet === document}
            onClick={() => setOnglet(document)}
            className={cn(
              "rounded-t-md border border-b-0 border-border px-3 py-1.5 text-sm",
              onglet === document ? "bg-background font-medium" : "bg-muted/40",
            )}
          >
            {libelle}
          </button>
        ))}
      </div>
      {pdf[onglet] ? (
        <iframe
          key={onglet}
          title={titre}
          src={`/api/candidatures/${encodeURIComponent(dossier)}/pdf/${onglet}`}
          className="w-full flex-1 rounded-b-md border border-border"
        />
      ) : (
        <p className="rounded-b-md border border-border p-4 text-sm text-muted-foreground">
          Pas encore compilé.
        </p>
      )}
    </section>
  );
}

function LigneDeSignalement({
  dossier,
  signalement,
  modifiable,
}: {
  dossier: string;
  signalement: Signalement;
  modifiable: boolean;
}) {
  const { action, erreur } = useAction(dossier, (geste: Geste) =>
    api.PUT("/api/candidatures/{dossier}/signalements/{affirmation_id}", {
      params: { path: { dossier, affirmation_id: signalement.id } },
      body: { geste },
    }),
  );
  return (
    <li
      role="group"
      aria-label={signalement.affirmation}
      className="rounded-md border border-border p-2"
    >
      <span className="text-xs font-medium uppercase text-destructive">
        {LIBELLES_STATUT[signalement.statut]}
      </span>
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
            className={cn(
              BOUTON,
              signalement.geste === geste && "bg-primary text-primary-foreground",
            )}
          >
            {libelle}
          </button>
        ))}
      </div>
      <MessageDErreur message={erreur} />
    </li>
  );
}

function Rapport({ relecture, modifiable }: { relecture: RelectureLue; modifiable: boolean }) {
  const enEchec = relecture.rapport?.checks.filter((c) => c.status !== "ok") ?? [];
  return (
    <section aria-label="Rapport de vérification" className="flex flex-col gap-3">
      <h3 className="font-semibold">Rapport de vérification</h3>
      {relecture.erreur_passe && (
        <p className="text-sm text-destructive">
          Passe de vérification en échec : {relecture.erreur_passe}
        </p>
      )}
      {relecture.signalements.length > 0 ? (
        <ul className="flex flex-col gap-2">
          {relecture.signalements.map((s) => (
            <LigneDeSignalement
              key={s.id}
              dossier={relecture.dossier}
              signalement={s}
              modifiable={modifiable}
            />
          ))}
        </ul>
      ) : (
        relecture.passe_a_jour && <p className="text-sm">Aucun signalement.</p>
      )}
      <div>
        <h4 className="text-sm font-semibold">Vérifications déterministes</h4>
        {relecture.rapport === null ? (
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
        {relecture.rapport?.avertissements.map((a, i) => (
          <p key={i} className="text-sm text-amber-800">
            {a.message}
          </p>
        ))}
      </div>
      {relecture.affirmations_etayees.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-semibold">
            Affirmations étayées ({relecture.affirmations_etayees.length})
          </summary>
          <ul className="mt-1 flex flex-col gap-2 text-sm">
            {relecture.affirmations_etayees.map((a) => (
              <li key={a.id}>
                <q>{a.affirmation}</q>
                <span className="block text-muted-foreground">
                  {a.fiche_id} : « {a.passage} »
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function Accroche({ accroche }: { accroche: RelectureLue["accroche"] }) {
  if (!accroche) return null;
  return (
    <section aria-label="Accroche du CV">
      <h3 className="font-semibold">Accroche du CV</h3>
      <p className="text-xs text-muted-foreground">
        {accroche.base ? `Par rapport à ${accroche.base}` : "Aucune Variante CV de base"}
      </p>
      <p className="mt-1">
        {accroche.segments.map((s, i) => {
          const espace = i > 0 ? " " : "";
          if (s.type === "ajout")
            return (
              <span key={i}>
                {espace}
                <ins className="bg-green-100 no-underline">{s.texte}</ins>
              </span>
            );
          if (s.type === "retrait")
            return (
              <span key={i}>
                {espace}
                <del className="bg-red-100 text-muted-foreground">{s.texte}</del>
              </span>
            );
          return <span key={i}>{espace + s.texte}</span>;
        })}
      </p>
    </section>
  );
}

function BoutonsDeDecision({
  decision,
  onDecide,
  desactive,
}: {
  decision: Decision | "proposee" | null;
  onDecide: (d: Decision) => void;
  desactive: boolean;
}) {
  if (decision === "acceptee" || decision === "refusee")
    return (
      <span className="text-sm font-medium">
        {decision === "acceptee" ? "Acceptée" : "Refusée"}
      </span>
    );
  return (
    <div className="flex gap-2">
      {(
        [
          ["acceptee", "Accepter"],
          ["refusee", "Refuser"],
        ] as const
      ).map(([d, libelle]) => (
        <button
          key={d}
          type="button"
          className={BOUTON}
          disabled={desactive}
          onClick={() => onDecide(d)}
        >
          {libelle}
        </button>
      ))}
    </div>
  );
}

function Propositions({ relecture, modifiable }: { relecture: RelectureLue; modifiable: boolean }) {
  const dossier = relecture.dossier;
  const modification = useAction(dossier, ({ id, decision }: { id: number; decision: Decision }) =>
    api.POST("/api/candidatures/{dossier}/modifications/{modification_id}", {
      params: { path: { dossier, modification_id: id } },
      body: { decision },
    }),
  );
  const surcharge = useAction(dossier, ({ macro, decision }: { macro: string; decision: Decision }) =>
    api.POST("/api/candidatures/{dossier}/surcharges/{macro}", {
      params: { path: { dossier, macro } },
      body: { decision },
    }),
  );
  if (relecture.modifications_de_contenu.length === 0 && relecture.surcharges.length === 0)
    return null;
  return (
    <section aria-label="Propositions" className="flex flex-col gap-2">
      <h3 className="font-semibold">Propositions</h3>
      <ul className="flex flex-col gap-2">
        {relecture.modifications_de_contenu.map((m) => (
          <li
            key={m.id}
            role="group"
            aria-label={`Modification de ${m.fichier}`}
            className="rounded-md border border-border p-2"
          >
            <span className="text-sm font-medium">{m.fichier}</span>
            <span className="block text-sm text-muted-foreground">{m.justification}</span>
            <pre className="my-2 overflow-x-auto rounded bg-muted/40 p-2 text-xs">
              {m.diff ?? "Le passage à remplacer ne figure plus dans le fichier."}
            </pre>
            <BoutonsDeDecision
              decision={m.statut}
              desactive={!modifiable || modification.action.isPending}
              onDecide={(decision) => modification.action.mutate({ id: m.id, decision })}
            />
          </li>
        ))}
        {relecture.surcharges.map((s) => (
          <li
            key={s.macro}
            role="group"
            aria-label={`Surcharge de \\${s.macro}`}
            className="rounded-md border border-border p-2"
          >
            <span className="text-sm font-medium">Surcharge de \{s.macro}</span>
            {s.justification && (
              <span className="block text-sm text-muted-foreground">{s.justification}</span>
            )}
            {s.valeur && <p className="my-2 text-sm">{s.valeur}</p>}
            <BoutonsDeDecision
              decision={s.decision}
              desactive={!modifiable || surcharge.action.isPending}
              onDecide={(decision) => surcharge.action.mutate({ macro: s.macro, decision })}
            />
          </li>
        ))}
      </ul>
      <MessageDErreur message={modification.erreur ?? surcharge.erreur} />
    </section>
  );
}

function Actions({ relecture }: { relecture: RelectureLue }) {
  const dossier = relecture.dossier;
  const navigate = useNavigate();
  const [confirmerAbandon, setConfirmerAbandon] = useState(false);
  const retour = () => navigate({ to: "/candidatures", search: { dossier } });
  const prete = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/prete", { params: { path: { dossier } } }),
  );
  const abandon = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/abandon", { params: { path: { dossier } } }),
  );
  const verification = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/verification", { params: { path: { dossier } } }),
  );
  const passeARelancer =
    relecture.statut === "pret_a_relire" &&
    !relecture.passe_a_jour &&
    !verification.action.isSuccess;
  return (
    <section aria-label="Marquer prête" className="flex flex-col gap-2 border-t border-border pt-3">
      {relecture.motifs_de_refus.length > 0 && (
        <ul className="text-sm text-muted-foreground">
          {relecture.motifs_de_refus.map((m) => (
            <li key={m}>{m}</li>
          ))}
        </ul>
      )}
      {verification.action.isSuccess && (
        <p className="text-sm">Vérification relancée : le rapport se mettra à jour.</p>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={BOUTON_PRINCIPAL}
          disabled={!relecture.prete_possible || prete.action.isPending}
          onClick={() => prete.action.mutate(undefined, { onSuccess: () => retour() })}
        >
          Marquer prête
        </button>
        {passeARelancer && (
          <button
            type="button"
            className={BOUTON}
            disabled={verification.action.isPending}
            onClick={() => verification.action.mutate(undefined)}
          >
            Relancer la vérification
          </button>
        )}
        {relecture.etat === "en_preparation" &&
          (confirmerAbandon ? (
            <button
              type="button"
              className={cn(BOUTON, "border-destructive text-destructive")}
              disabled={abandon.action.isPending}
              onClick={() => abandon.action.mutate(undefined, { onSuccess: () => retour() })}
            >
              Confirmer l'abandon (brouillons supprimés)
            </button>
          ) : (
            <button type="button" className={BOUTON} onClick={() => setConfirmerAbandon(true)}>
              Abandonner
            </button>
          ))}
      </div>
      <MessageDErreur message={prete.erreur ?? abandon.erreur ?? verification.erreur} />
    </section>
  );
}

/** L'écran de Relecture du Dossier : le panneau de la Candidature élargi en plein écran. Sur PC,
 * les PDF à gauche et le rapport à droite ; sur téléphone, le même contenu empilé. */
export function Relecture({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  const relecture = useQuery({
    queryKey: ["relecture", dossier],
    queryFn: async () =>
      (
        await api.GET("/api/candidatures/{dossier}/relecture", {
          params: { path: { dossier } },
        })
      ).data ?? null,
  });
  const r = relecture.data;
  const modifiable = r?.etat === "en_preparation";
  return (
    <aside
      aria-label={`Relecture du Dossier ${dossier}`}
      data-relecture
      className="fixed inset-0 z-50 overflow-y-auto bg-background p-4"
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Relecture du Dossier</h2>
          <p className="text-sm text-muted-foreground">{dossier}</p>
        </div>
        <Link
          to="/candidatures"
          search={{ dossier }}
          aria-label="Fermer"
          className="rounded-md p-1 hover:bg-muted"
        >
          <X className="size-5" aria-hidden />
        </Link>
      </div>
      {relecture.isPending && <p className="mt-4 text-sm">Chargement…</p>}
      {relecture.isFetched && r === null && (
        <p className="mt-4 text-sm">Aucun Dossier pour cette Candidature.</p>
      )}
      {r && r.statut === "en_attente" && (
        <p className="mt-4 text-sm">Le Dossier est en cours de génération.</p>
      )}
      {r && r.statut === "echec" && (
        <p className="mt-4 text-sm text-destructive">La génération a échoué : {r.erreur}</p>
      )}
      {r && r.statut === "pret_a_relire" && (
        <div
          data-disposition={surPc ? "cote" : "empilee"}
          className={cn("mt-4 gap-6", surPc ? "grid grid-cols-2" : "flex flex-col")}
        >
          <Pdf dossier={dossier} pdf={r.pdf} />
          <div className="flex flex-col gap-6">
            <Rapport relecture={r} modifiable={modifiable} />
            <Accroche accroche={r.accroche} />
            <Propositions relecture={r} modifiable={modifiable} />
            <Actions relecture={r} />
          </div>
        </div>
      )}
    </aside>
  );
}
