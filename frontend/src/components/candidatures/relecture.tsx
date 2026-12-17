import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { cn } from "@/lib/utils";
import { ChecksDuRapport, LigneDeSignalement } from "./verification";
import { VueLaterale } from "./vue-laterale";

type RelectureLue = components["schemas"]["Relecture"];
type Decision = "acceptee" | "refusee";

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

/** Les PDF compilés : leur URL porte l'empreinte des brouillons, pour que l'écran les recharge
 * quand ils sont réécrits (Tour de relecture, surcharge retirée). */
function Pdf({
  dossier,
  pdf,
  empreinte,
}: {
  dossier: string;
  pdf: RelectureLue["pdf"];
  empreinte: string;
}) {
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
          key={`${onglet}-${empreinte}`}
          title={titre}
          src={`/api/candidatures/${encodeURIComponent(dossier)}/pdf/${onglet}?v=${empreinte}`}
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

type FaitNouveau = RelectureLue["faits_nouveaux"][number];

/** Le diff unifié que la confirmation ferait à la Fiche projet : les lignes ajoutées en vert. */
function DiffDeFiche({ diff }: { diff: string }) {
  if (!diff) return <p className="text-xs text-muted-foreground">Déjà dans la Fiche projet.</p>;
  return (
    <pre className="overflow-x-auto rounded-md bg-muted p-2 text-xs" aria-label="Diff de la Fiche projet">
      {diff
        .split("\n")
        .filter((ligne) => ligne !== "")
        .map((ligne, i) => (
          <span
            key={i}
            className={cn("block", ligne.startsWith("+") && "bg-green-100", ligne.startsWith("-") && "bg-red-100")}
          >
            {ligne}
          </span>
        ))}
    </pre>
  );
}

/** La proposition d'ajout à une Fiche projet du geste Fait nouveau (#115) : le texte est
 * l'affirmation signalée, la Fiche celle de la citation ; Théo retouche, voit le diff, puis
 * confirme (le commit dans le Dépôt emploi) ou abandonne (rien n'est écrit). */
function FormulaireDeFaitNouveau({
  relecture,
  fait,
  onAbandon,
}: {
  relecture: RelectureLue;
  fait: FaitNouveau;
  onAbandon: () => void;
}) {
  const dossier = relecture.dossier;
  const [fiche, setFiche] = useState(fait.fiche_id ?? "");
  const [texte, setTexte] = useState(fait.texte);
  const [propose, setPropose] = useState({ fiche, texte });
  useEffect(() => {
    const minuteur = setTimeout(() => setPropose({ fiche, texte }), 250);
    return () => clearTimeout(minuteur);
  }, [fiche, texte]);
  const path = { dossier, affirmation_id: fait.affirmation_id };
  const apercu = useQuery({
    queryKey: ["apercu-fait-nouveau", dossier, fait.affirmation_id, propose.fiche, propose.texte],
    enabled: propose.fiche !== "" && propose.texte.trim() !== "",
    queryFn: async () => {
      const { data, error } = await api.POST(
        "/api/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau/apercu",
        { params: { path }, body: { fiche_id: propose.fiche, texte: propose.texte } },
      );
      if (!data) throw new Error(String((error as { detail?: unknown })?.detail ?? "Aperçu indisponible"));
      return data.diff;
    },
  });
  const confirmation = useAction(dossier, (corps: { fiche_id: string; texte: string }) =>
    api.POST("/api/candidatures/{dossier}/signalements/{affirmation_id}/fait-nouveau", {
      params: { path },
      body: corps,
    }),
  );
  return (
    <form
      aria-label={`Fait nouveau : ${fait.texte}`}
      className="mt-2 flex flex-col gap-2 rounded-md border border-border p-2"
      onSubmit={(e) => {
        e.preventDefault();
        confirmation.action.mutate({ fiche_id: fiche, texte: texte.trim() });
      }}
    >
      <label className="text-sm" htmlFor={`fait-fiche-${fait.affirmation_id}`}>
        Fiche projet
      </label>
      <select
        id={`fait-fiche-${fait.affirmation_id}`}
        value={fiche}
        onChange={(e) => setFiche(e.target.value)}
        className="rounded-md border border-border p-2 text-sm"
      >
        <option value="">Choisir une Fiche projet</option>
        {relecture.fiches_projet.map((f) => (
          <option key={f.id} value={f.id}>
            {f.titre}
          </option>
        ))}
      </select>
      <label className="text-sm" htmlFor={`fait-texte-${fait.affirmation_id}`}>
        Fait à ajouter
      </label>
      <textarea
        id={`fait-texte-${fait.affirmation_id}`}
        value={texte}
        onChange={(e) => setTexte(e.target.value)}
        rows={2}
        className="rounded-md border border-border p-2 text-sm"
      />
      {apercu.data !== undefined && <DiffDeFiche diff={apercu.data} />}
      {apercu.error && <MessageDErreur message={apercu.error.message} />}
      <div className="flex gap-2">
        <button
          type="submit"
          className={BOUTON_PRINCIPAL}
          disabled={!fiche || !texte.trim() || confirmation.action.isPending}
        >
          Confirmer
        </button>
        <button type="button" className={BOUTON} onClick={onAbandon}>
          Abandonner
        </button>
      </div>
      <MessageDErreur message={confirmation.erreur} />
    </form>
  );
}

/** Sous un signalement au geste Fait nouveau : la proposition d'ajout, ou sa confirmation. */
function PropositionDeFaitNouveau({
  relecture,
  signalement,
}: {
  relecture: RelectureLue;
  signalement: RelectureLue["signalements"][number];
}) {
  const [abandonnee, setAbandonnee] = useState(false);
  const fait = relecture.faits_nouveaux.find((f) => f.affirmation_id === signalement.id);
  if (!fait) return null;
  if (fait.confirme)
    return <p className="mt-1 text-sm">Ajouté à la Fiche projet : « {fait.texte} »</p>;
  if (abandonnee || signalement.geste !== "fait_nouveau") return null;
  return (
    <FormulaireDeFaitNouveau
      relecture={relecture}
      fait={fait}
      onAbandon={() => setAbandonnee(true)}
    />
  );
}

function Rapport({ relecture, modifiable }: { relecture: RelectureLue; modifiable: boolean }) {
  const queryClient = useQueryClient();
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
              signalement={s}
              suite={
                modifiable && <PropositionDeFaitNouveau relecture={relecture} signalement={s} />
              }
              modifiable={modifiable}
              enregistrer={(geste) =>
                api.PUT("/api/candidatures/{dossier}/signalements/{affirmation_id}", {
                  params: { path: { dossier: relecture.dossier, affirmation_id: s.id } },
                  body: { geste },
                })
              }
              apres={() =>
                Promise.all([
                  queryClient.invalidateQueries({ queryKey: ["relecture", relecture.dossier] }),
                  queryClient.invalidateQueries({ queryKey: ["candidatures"] }),
                ])
              }
            />
          ))}
        </ul>
      ) : (
        relecture.passe_a_jour && <p className="text-sm">Aucun signalement.</p>
      )}
      <ChecksDuRapport rapport={relecture.rapport} />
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

type SegmentLu = NonNullable<RelectureLue["accroche"]>["segments"][number];

/** Un diff mot à mot : les ajouts soulignés en vert, les retraits barrés en rouge. */
function Segments({ segments }: { segments: SegmentLu[] }) {
  return (
    <>
      {segments.map((s, i) => {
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
    </>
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
        <Segments segments={accroche.segments} />
      </p>
    </section>
  );
}

const LIBELLES_DES_TEXTES: Record<string, string> = {
  motivation: "Motivation",
  cvaccroche: "Accroche du CV",
  jobtitle: "Intitulé du CV",
};

/** Le retour libre : il fait régénérer la Variante CV et la lettre. Après un échec, le retour
 * est proposé de nouveau. Le champ n'est jamais vidé ici : le formulaire est démonté pendant la
 * régénération, et remonté à neuf après chaque tour (`key`), si bien qu'un échec immédiat ne
 * peut pas effacer le retour à redonner. */
function FormulaireDeRetour({ relecture }: { relecture: RelectureLue }) {
  const dossier = relecture.dossier;
  const enEchec = relecture.retour_en_echec;
  const [retour, setRetour] = useState(enEchec ?? "");
  useEffect(() => {
    if (enEchec) setRetour((actuel) => actuel || enEchec);
  }, [enEchec]);
  const regeneration = useAction(dossier, (texte: string) =>
    api.POST("/api/candidatures/{dossier}/retour", {
      params: { path: { dossier } },
      body: { retour: texte },
    }),
  );
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        regeneration.action.mutate(retour.trim());
      }}
    >
      <label className="text-sm" htmlFor="retour-libre">
        Retour libre
      </label>
      <textarea
        id="retour-libre"
        value={retour}
        onChange={(e) => setRetour(e.target.value)}
        rows={3}
        className="rounded-md border border-border p-2 text-sm"
      />
      <button
        type="submit"
        className={BOUTON}
        disabled={!retour.trim() || regeneration.action.isPending}
      >
        Régénérer
      </button>
      <MessageDErreur message={regeneration.erreur} />
    </form>
  );
}

/** Les ajouts aux interdits stylistiques du `CLAUDE.md` proposés par l'agent : ils portent sur
 * tout le Dépôt emploi, et restent décidables après la Relecture. */
function PropositionsDInterdit({ relecture }: { relecture: RelectureLue }) {
  const dossier = relecture.dossier;
  const interdit = useAction(
    dossier,
    ({ numero, decision }: { numero: number; decision: Decision }) =>
      api.POST("/api/candidatures/{dossier}/tours/{numero}/interdit", {
        params: { path: { dossier, numero } },
        body: { decision },
      }),
  );
  return (
    <>
      {relecture.interdits_proposes.map((p) => (
        <div
          key={p.numero}
          role="group"
          aria-label={`Interdit stylistique proposé au tour ${p.numero}`}
          className="rounded-md border border-border p-2"
        >
          <span className="text-sm font-medium">
            Interdit stylistique proposé pour le CLAUDE.md
          </span>
          <p className="my-2 text-sm">{p.interdit}</p>
          <BoutonsDeDecision
            decision={p.decision ?? null}
            desactive={interdit.action.isPending}
            onDecide={(decision) => interdit.action.mutate({ numero: p.numero, decision })}
          />
        </div>
      ))}
      <MessageDErreur message={interdit.erreur} />
    </>
  );
}

/** La version relue avant le dernier tour, en diff avec les brouillons, sans son PDF. */
function VersionPrecedente({
  precedente,
}: {
  precedente: NonNullable<RelectureLue["version_precedente"]>;
}) {
  return (
    <section aria-label="Version précédente" className="flex flex-col gap-1">
      <h4 className="text-sm font-semibold">Version précédente (tour {precedente.numero})</h4>
      <p className="text-xs text-muted-foreground">Retour : « {precedente.retour} »</p>
      {precedente.textes.map((t) => (
        <p key={t.macro} className="text-sm">
          <span className="block text-xs text-muted-foreground">
            {LIBELLES_DES_TEXTES[t.macro] ?? t.macro}
          </span>
          <Segments segments={t.segments} />
        </p>
      ))}
    </section>
  );
}

/** Le Tour de relecture : le compteur, le retour libre ou la régénération en cours, les
 * interdits stylistiques proposés et la version précédente. */
function TourDeRelecture({
  relecture,
  modifiable,
}: {
  relecture: RelectureLue;
  modifiable: boolean;
}) {
  return (
    <section aria-label="Tour de relecture" className="flex flex-col gap-2">
      <h3 className="font-semibold">Tour de relecture</h3>
      <p className="text-xs text-muted-foreground">
        {relecture.tours === 0
          ? "Aucun tour de relecture"
          : `${relecture.tours} tour${relecture.tours > 1 ? "s" : ""} de relecture`}
      </p>
      {relecture.erreur_tour && (
        <p className="text-sm text-destructive">
          La dernière régénération n'a pas abouti, le Dossier est inchangé :{" "}
          {relecture.erreur_tour}
        </p>
      )}
      {relecture.retour_en_cours !== null ? (
        <p className="text-sm">
          Régénération en cours, avec le retour : « {relecture.retour_en_cours} »
        </p>
      ) : (
        modifiable && <FormulaireDeRetour key={relecture.tours} relecture={relecture} />
      )}
      <PropositionsDInterdit relecture={relecture} />
      {relecture.version_precedente && (
        <VersionPrecedente precedente={relecture.version_precedente} />
      )}
    </section>
  );
}

/** Les décisions que le serveur sait changer : une surcharge acceptée peut être refusée (la
 * macro est alors retirée de la lettre) ; une surcharge refusée ne peut pas être rétablie (la
 * macro n'est plus dans la lettre), ni une modification de contenu décidée (le serveur répond
 * 409). */
function BoutonsDeDecision({
  decision,
  onDecide,
  desactive,
  revisable = false,
}: {
  decision: Decision | "proposee" | null;
  onDecide: (d: Decision) => void;
  desactive: boolean;
  revisable?: boolean;
}) {
  if (decision === "acceptee" || decision === "refusee")
    return (
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium">
          {decision === "acceptee" ? "Acceptée" : "Refusée"}
        </span>
        {revisable && decision === "acceptee" && (
          <button
            type="button"
            className={BOUTON}
            disabled={desactive}
            onClick={() => onDecide("refusee")}
          >
            Refuser
          </button>
        )}
      </div>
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
              revisable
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
  // `reussi` compte aussi les vérifications non évaluées, qui bloquent « Marquer prête ».
  const verificationEnEchec = relecture.rapport ? !relecture.rapport.reussi : false;
  const verificationARelancer =
    relecture.etat === "en_preparation" &&
    relecture.statut === "pret_a_relire" &&
    (!relecture.passe_a_jour || verificationEnEchec) &&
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
        {verificationARelancer && (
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
    // Pendant une régénération, l'écran se relit jusqu'à la nouvelle version.
    refetchInterval: (requete) => (requete.state.data?.retour_en_cours ? 5000 : false),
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
    <VueLaterale
      aria-label={`Relecture du Dossier ${dossier}`}
      data-relecture
      surPc={surPc}
      pleinEcran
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
          <Pdf dossier={dossier} pdf={r.pdf} empreinte={r.empreinte} />
          <div className="flex flex-col gap-6">
            <Rapport relecture={r} modifiable={modifiable} />
            <Accroche accroche={r.accroche} />
            <Propositions relecture={r} modifiable={modifiable} />
            <TourDeRelecture relecture={r} modifiable={modifiable} />
            <Actions relecture={r} />
          </div>
        </div>
      )}
    </VueLaterale>
  );
}
