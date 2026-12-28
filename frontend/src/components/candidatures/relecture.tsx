import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "@/api/client";
import type { components, paths } from "@/api/schema";
import { usePont } from "@/lib/pont";
import { cn } from "@/lib/utils";
import { BOUTON, BOUTON_PRINCIPAL, MessageDErreur, useAction } from "./actions";
import { PropositionDeFaitNouveau } from "./fait-nouveau";
import { ChecksDuRapport, LigneDeSignalement } from "./verification";
import { VueLaterale } from "./vue-laterale";

type RelectureLue = components["schemas"]["Relecture"];
type Decision = "acceptee" | "refusee";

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

/** Les Pièges anti-IA de l'Offre (#121) : des phrases adressées à une IA, repérées par le code
 * dans le texte de l'Offre. Un bandeau à lire, pas un signalement : aucun geste à donner. */
function PiegesAntiIa({ pieges }: { pieges: string[] }) {
  if (pieges.length === 0) return null;
  return (
    <section
      aria-label="Pièges anti-IA de l'Offre"
      className="rounded-md border border-amber-500/60 bg-amber-50 p-3 text-sm dark:bg-amber-950/40"
    >
      <p className="font-semibold">L'Offre s'adresse à une IA</p>
      <p className="mt-1">
        Le recruteur y glisse peut-être un piège pour repérer les candidatures générées : vérifiez
        que les textes du Dossier n'obéissent pas à ces phrases.
      </p>
      <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
        {pieges.map((piege) => (
          <li key={piege}>
            <q>{piege}</q>
          </li>
        ))}
      </ul>
    </section>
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
              suite={<PropositionDeFaitNouveau relecture={relecture} signalement={s} />}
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

type MacroRetouchable =
  paths["/api/candidatures/{dossier}/textes/{macro}"]["put"]["parameters"]["path"]["macro"];

/** Au-delà, une vérification qui ne revient pas n'est plus attendue : l'écran cesse de se
 * relire et laisse « Relancer la vérification ». */
const DELAI_DE_VERIFICATION = 5 * 60 * 1000;

/** La Passe attend de revenir sur le texte que l'utilisateur vient de retoucher : seulement depuis une
 * retouche de cet écran, tant que la Passe n'est ni à jour ni en échec. */
function verificationAttendue(lue: RelectureLue | null | undefined, depuis: number | null) {
  return (
    depuis !== null &&
    Date.now() - depuis < DELAI_DE_VERIFICATION &&
    lue?.etat === "en_preparation" &&
    lue.statut === "pret_a_relire" &&
    !lue.passe_a_jour &&
    !lue.erreur_passe
  );
}

/** Un texte édité à la main. Le brouillon de saisie repart du texte du serveur à chaque
 * changement de celui-ci (`key` du parent), si bien qu'une régénération ou une autre édition le
 * remplace. */
function ChampEdite({
  dossier,
  macro,
  libelle,
  bouton,
  valeur,
  apres,
}: {
  dossier: string;
  macro: MacroRetouchable;
  libelle: string;
  bouton: string;
  valeur: string;
  apres: () => void;
}) {
  const [texte, setTexte] = useState(valeur);
  const edition = useAction(dossier, (nouveau: string) =>
    api.PUT("/api/candidatures/{dossier}/textes/{macro}", {
      params: { path: { dossier, macro } },
      body: { texte: nouveau },
    }),
  );
  const id = `edition-${macro}`;
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        edition.action.mutate(texte.trim(), { onSuccess: apres });
      }}
    >
      <label className="text-sm" htmlFor={id}>
        {libelle}
      </label>
      <p className="text-xs text-muted-foreground">
        Source LaTeX, comme celle de l'agent : écrire \\% pour un pour cent.
      </p>
      <textarea
        id={id}
        value={texte}
        onChange={(e) => setTexte(e.target.value)}
        rows={macro === "motivation" ? 8 : 3}
        className="rounded-md border border-border p-2 text-sm"
      />
      <button
        type="submit"
        className={BOUTON}
        disabled={!texte.trim() || texte.trim() === valeur.trim() || edition.action.isPending}
      >
        {bouton}
      </button>
      <MessageDErreur message={edition.erreur} />
    </form>
  );
}

/** La retouche de `\\motivation` et de `\\cvaccroche` : le brouillon est réécrit et
 * recompilé, puis les vérifications et la Passe de vérification repartent sur le texte modifié.
 * Ce n'est pas un Tour de relecture. Masquée pendant une régénération, qui réécrit les mêmes
 * brouillons. */
function Retouche({
  relecture,
  enAttente,
  apres,
}: {
  relecture: RelectureLue;
  enAttente: boolean;
  apres: () => void;
}) {
  const dossier = relecture.dossier;
  return (
    <section aria-label="Retouche" className="flex flex-col gap-3">
      <h3 className="font-semibold">Retouche</h3>
      {enAttente && (
        <p role="status" className="text-sm text-muted-foreground">
          Vérification en cours sur le texte modifié…
        </p>
      )}
      {relecture.motivation !== null && (
        <ChampEdite
          key={`motivation-${relecture.motivation}`}
          dossier={dossier}
          macro="motivation"
          libelle="Motivation"
          bouton="Enregistrer la motivation"
          valeur={relecture.motivation}
          apres={apres}
        />
      )}
      {relecture.cvaccroche !== null && (
        <ChampEdite
          key={`cvaccroche-${relecture.cvaccroche}`}
          dossier={dossier}
          macro="cvaccroche"
          libelle="Accroche du CV"
          bouton="Enregistrer l'accroche"
          valeur={relecture.cvaccroche}
          apres={apres}
        />
      )}
    </section>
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
          La dernière régénération n'a pas abouti, le Dossier est inchangé : {relecture.erreur_tour}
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

/** Un retour en arrière que le serveur sait faire sur une décision déjà prise (#116). Sans retour,
 * la décision est définitive (une modification refusée, une surcharge dont la valeur n'est plus
 * gardée). */
type Retour = { libelle: string; onClick: () => void };

const DECIDEES = { acceptee: "Acceptée", refusee: "Refusée", annulee: "Annulée" } as const;

function BoutonsDeDecision({
  decision,
  onDecide,
  desactive,
  retours = [],
}: {
  decision: Decision | "annulee" | "proposee" | null;
  onDecide: (d: Decision) => void;
  desactive: boolean;
  retours?: Retour[];
}) {
  if (decision !== null && decision !== "proposee")
    return (
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium">{DECIDEES[decision]}</span>
        {retours.map((r) => (
          <button
            key={r.libelle}
            type="button"
            className={BOUTON}
            disabled={desactive}
            onClick={r.onClick}
          >
            {r.libelle}
          </button>
        ))}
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

/** Une modification acceptée s'annule ; une modification annulée peut être acceptée de nouveau
 * (jusqu'au prochain Tour de relecture), mais pas refusée. */
function retoursDeModification(
  m: RelectureLue["modifications_de_contenu"][number],
  actions: { annuler: () => void; accepter: () => void },
): Retour[] {
  if (m.statut === "acceptee") return [{ libelle: "Annuler", onClick: actions.annuler }];
  if (m.statut === "annulee") return [{ libelle: "Accepter", onClick: actions.accepter }];
  return [];
}

/** Une surcharge acceptée se refuse ; une surcharge refusée se rétablit tant que sa valeur est
 * gardée (elle devient caduque quand une génération ou un Tour de relecture réécrit la lettre). */
function retoursDeSurcharge(
  s: RelectureLue["surcharges"][number],
  decider: (d: Decision) => void,
): Retour[] {
  if (s.decision === "acceptee") return [{ libelle: "Refuser", onClick: () => decider("refusee") }];
  if (s.decision === "refusee" && s.valeur_retiree)
    return [{ libelle: "Accepter", onClick: () => decider("acceptee") }];
  return [];
}

function Propositions({ relecture, modifiable }: { relecture: RelectureLue; modifiable: boolean }) {
  const dossier = relecture.dossier;
  const modification = useAction(dossier, ({ id, decision }: { id: number; decision: Decision }) =>
    api.POST("/api/candidatures/{dossier}/modifications/{modification_id}", {
      params: { path: { dossier, modification_id: id } },
      body: { decision },
    }),
  );
  const annulation = useAction(dossier, (id: number) =>
    api.POST("/api/candidatures/{dossier}/modifications/{modification_id}/annulation", {
      params: { path: { dossier, modification_id: id } },
    }),
  );
  const surcharge = useAction(
    dossier,
    ({ macro, decision }: { macro: string; decision: Decision }) =>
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
              retours={retoursDeModification(m, {
                annuler: () => annulation.action.mutate(m.id),
                accepter: () => modification.action.mutate({ id: m.id, decision: "acceptee" }),
              })}
              desactive={
                !modifiable || modification.action.isPending || annulation.action.isPending
              }
              onDecide={(decision) => modification.action.mutate({ id: m.id, decision })}
            />
            {m.autres_dossiers.length > 0 && (
              <p className="mt-1 text-xs text-muted-foreground">
                Ce fichier de contenu est aussi celui du CV de {m.autres_dossiers.join(", ")} :
                accepter ou annuler la modification les change aussi, et leur vérification repart.
              </p>
            )}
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
            {s.valeur_retiree && (
              <p className="my-2 text-sm text-muted-foreground">
                Retirée de la lettre : <del>{s.valeur_retiree}</del>
              </p>
            )}
            {s.decision === "refusee" && !s.valeur && !s.valeur_retiree && (
              <p className="my-2 text-sm text-muted-foreground">
                Valeur non gardée, non rétablissable (le refus a été repris après une erreur).
              </p>
            )}
            <BoutonsDeDecision
              decision={s.decision}
              retours={retoursDeSurcharge(s, (decision) =>
                surcharge.action.mutate({ macro: s.macro, decision }),
              )}
              desactive={!modifiable || surcharge.action.isPending}
              onDecide={(decision) => surcharge.action.mutate({ macro: s.macro, decision })}
            />
          </li>
        ))}
      </ul>
      <MessageDErreur message={modification.erreur ?? annulation.erreur ?? surcharge.erreur} />
    </section>
  );
}

function Actions({ relecture }: { relecture: RelectureLue }) {
  const dossier = relecture.dossier;
  const navigate = useNavigate();
  const pont = usePont();
  const [confirmerAbandon, setConfirmerAbandon] = useState(false);
  const retour = () => navigate({ to: "/candidatures", search: { dossier } });
  const prete = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/prete", { params: { path: { dossier } } }),
  );
  const abandon = useAction(dossier, async () => {
    const resultat = await api.POST("/api/candidatures/{dossier}/abandon", {
      params: { path: { dossier } },
    });
    // Ici, et non dans `onSuccess` de `mutate`, sauté si la vue a déjà changé de Candidature.
    if (resultat.response.ok) pont?.fermer(dossier);
    return resultat;
  });
  const verification = useAction(dossier, () =>
    api.POST("/api/candidatures/{dossier}/verification", { params: { path: { dossier } } }),
  );
  // `reussi` compte aussi les vérifications non évaluées, qui bloquent « Marquer prête ».
  const verificationEnEchec = relecture.rapport ? !relecture.rapport.reussi : false;
  const verificationARelancer =
    relecture.etat === "en_preparation" &&
    relecture.statut === "pret_a_relire" &&
    (!relecture.passe_a_jour ||
      relecture.passe_forcee ||
      relecture.erreur_passe !== null ||
      verificationEnEchec) &&
    !verification.action.isPending;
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
  const [retoucheLe, setRetoucheLe] = useState<number | null>(null);
  const relecture = useQuery({
    queryKey: ["relecture", dossier],
    // Pendant une régénération, l'écran se relit jusqu'à la nouvelle version ; après une
    // retouche, jusqu'au rapport de la Passe sur le texte modifié (ou son échec).
    refetchInterval: (requete) => {
      const lue = requete.state.data;
      return lue?.retour_en_cours || verificationAttendue(lue, retoucheLe) ? 5000 : false;
    },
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
            <PiegesAntiIa pieges={r.pieges_anti_ia} />
            <Rapport relecture={r} modifiable={modifiable} />
            <Accroche accroche={r.accroche} />
            <Propositions relecture={r} modifiable={modifiable} />
            {modifiable && r.retour_en_cours === null && (
              <Retouche
                relecture={r}
                enAttente={verificationAttendue(r, retoucheLe)}
                apres={() => setRetoucheLe(Date.now())}
              />
            )}
            <TourDeRelecture relecture={r} modifiable={modifiable} />
            <Actions relecture={r} />
          </div>
        </div>
      )}
    </VueLaterale>
  );
}
