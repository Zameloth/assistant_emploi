import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { Download, ExternalLink, MonitorSmartphone, Share, X } from "lucide-react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { useOuverture } from "@/lib/ouverture";
import { type Pont, usePont } from "@/lib/pont";
import { MessageDErreur } from "./actions";
import { LIBELLES_ETAT } from "./libelles";
import { VueLaterale } from "./vue-laterale";
import {
  ChampsUsuelsDuProfil,
  LettreEnTexte,
  Pretentions,
  PreRemplir,
  QuestionsDeFormulaire,
  useFormulaire,
} from "./formulaire";

type Pdf = components["schemas"]["PdfAJoindre"];

const BOUTON =
  "flex items-center gap-2 rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";

/** Le téléphone sait-il partager des fichiers ? (iOS Safari : oui, depuis la PWA aussi) */
function peutPartagerDesFichiers(): boolean {
  return (
    typeof navigator.canShare === "function" &&
    navigator.canShare({ files: [new File([""], "test.pdf", { type: "application/pdf" })] })
  );
}

const cheminDuPdf = (dossier: string, document: Pdf["document"]) =>
  `/api/candidatures/${encodeURIComponent(dossier)}/envoi/pdf/${document}`;

/** Un PDF à joindre par la feuille de partage : il est chargé d'avance, car iOS n'ouvre la
 * feuille que dans le geste même de l'utilisateur, sans attente réseau entre les deux. */
function PdfAPartager({ dossier, pdf }: { dossier: string; pdf: Pdf }) {
  const fichier = useQuery({
    queryKey: ["envoi", dossier, "pdf", pdf.document],
    queryFn: async () => {
      const { data } = await api.GET("/api/candidatures/{dossier}/envoi/pdf/{document}", {
        params: { path: { dossier, document: pdf.document } },
        parseAs: "blob",
      });
      return data ? new File([data], pdf.nom, { type: "application/pdf" }) : null;
    },
    staleTime: Infinity,
  });
  return (
    <button
      type="button"
      className={BOUTON}
      disabled={!fichier.data}
      onClick={() => {
        if (fichier.data) {
          // L'utilisateur qui ferme la feuille sans choisir rejette la promesse : rien à signaler.
          navigator.share({ files: [fichier.data] }).catch(() => {});
        }
      }}
    >
      <Share className="size-4" aria-hidden />
      <span>
        Partager <span className="sr-only">{pdf.nom}</span>
      </span>
      <span aria-hidden className="truncate text-muted-foreground">
        {pdf.nom}
      </span>
    </button>
  );
}

function PdfsAJoindre({ dossier, pdfs }: { dossier: string; pdfs: Pdf[] }) {
  const partage = peutPartagerDesFichiers();
  return (
    <section aria-label="PDF" className="mt-4">
      <h3 className="text-sm font-semibold">PDF</h3>
      {pdfs.length === 0 && (
        <p className="mt-1 text-sm text-muted-foreground">Aucun PDF dans le dossier.</p>
      )}
      <ul className="mt-1 flex flex-col gap-1">
        {pdfs.map((pdf) => (
          <li key={pdf.document}>
            {partage ? (
              <PdfAPartager dossier={dossier} pdf={pdf} />
            ) : (
              <a href={cheminDuPdf(dossier, pdf.document)} download={pdf.nom} className={BOUTON}>
                <Download className="size-4" aria-hidden />
                <span>
                  Télécharger <span className="sr-only">{pdf.nom}</span>
                </span>
                <span aria-hidden className="truncate text-muted-foreground">
                  {pdf.nom}
                </span>
              </a>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** « Ouvrir dans le navigateur supervisé » (#64) : l'ordre part dans la file du `pilote`, qui
 * ouvre l'Offre dans un nouvel onglet de Neko, où l'utilisateur la voit. */
function OuvrirDansLeNavigateurSupervise({ dossier }: { dossier: string }) {
  const [erreur, setErreur] = useState<string | null>(null);
  const ouvrir = useMutation({
    mutationFn: async () => {
      const { response, error } = await api.POST("/api/candidatures/{dossier}/envoi/navigateur", {
        params: { path: { dossier } },
      });
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onError: (e: Error) => setErreur(e.message),
  });
  return (
    <div className="mt-2 flex flex-col gap-1">
      <button
        type="button"
        className={`${BOUTON} justify-center`}
        disabled={ouvrir.isPending}
        onClick={() => ouvrir.mutate()}
      >
        <MonitorSmartphone className="size-4" aria-hidden />
        Ouvrir dans le navigateur supervisé
      </button>
      {ouvrir.isSuccess && (
        <p role="status" className="text-sm text-muted-foreground">
          Ordre envoyé : l'Offre s'ouvre dans Neko.
        </p>
      )}
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
    </div>
  );
}

/** « Ouvrir l'Offre » dans le panneau de l'extension (#125) : l'onglet de la Candidature s'ouvre à
 * côté, ou revient devant s'il est encore ouvert. */
function OuvrirDansUnOnglet({
  dossier,
  url,
  pont,
  ouverture,
}: {
  dossier: string;
  url: string;
  pont: Pont;
  ouverture: ReturnType<typeof useOuverture>;
}) {
  const ouvrir = useMutation({ mutationFn: () => pont.ouvrir(dossier, url) });
  return (
    <div className="mt-4 flex flex-col gap-1">
      <button
        type="button"
        className="flex items-center justify-center gap-2 rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
        disabled={ouvrir.isPending}
        onClick={() => {
          ouverture.onClick();
          ouvrir.mutate();
        }}
      >
        <ExternalLink className="size-4" aria-hidden />
        Ouvrir l'Offre
      </button>
      <MessageDErreur message={ouvrir.error?.message ?? null} />
    </div>
  );
}

/** « Je l'ai envoyé » : la Candidature passe à « envoyée », datée du jour, avec la Source
 * utilisée (pré-remplie) ; le Dépôt y ajoute la Variante CV. */
function JeLAiEnvoye({ dossier, sourceSuggeree }: { dossier: string; sourceSuggeree: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const pont = usePont();
  const [source, setSource] = useState(sourceSuggeree);
  const [erreur, setErreur] = useState<string | null>(null);
  const envoyer = useMutation({
    mutationFn: async (valeur: string) => {
      const { response, error } = await api.POST("/api/candidatures/{dossier}/envoi", {
        params: { path: { dossier } },
        body: { source: valeur },
      });
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: async () => {
      pont?.fermer(dossier);
      await queryClient.invalidateQueries({ queryKey: ["candidatures"] });
      await queryClient.invalidateQueries({ queryKey: ["envoi", dossier] });
    },
    onError: (e: Error) => setErreur(e.message),
  });
  const soumettre = (e: FormEvent) => {
    e.preventDefault();
    if (!source.trim()) return;
    envoyer.mutate(source.trim(), {
      // Sauté si la vue a déjà changé de Candidature : on ne quitte pas la nouvelle.
      onSuccess: () => void navigate({ to: "/candidatures", search: { dossier } }),
    });
  };
  return (
    <form aria-label="Je l'ai envoyé" onSubmit={soumettre} className="mt-6 flex flex-col gap-2">
      <label className="flex flex-col gap-1 text-sm">
        Source utilisée
        <input
          value={source}
          onChange={(e) => setSource(e.target.value)}
          className="rounded-md border border-border bg-background px-2 py-1.5 text-sm"
        />
      </label>
      <button
        type="submit"
        disabled={!source.trim() || envoyer.isPending}
        className="rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
      >
        Je l'ai envoyé
      </button>
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
    </form>
  );
}

/** La vue Envoi d'un Dossier « prête » (#63), dans l'ordre où l'utilisateur s'en sert sur le
 * téléphone : ouvrir l'Offre, joindre les PDF, copier les champs, la lettre et les Réponses,
 * puis « Je l'ai envoyé ». Latérale sur PC, plein écran sur téléphone. */
export function Envoi({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  const lu = useQuery({
    queryKey: ["envoi", dossier],
    queryFn: async () =>
      (await api.GET("/api/candidatures/{dossier}/envoi", { params: { path: { dossier } } }))
        .data ?? null,
  });
  const e = lu.data;
  const ouverture = useOuverture(e?.offre_id ?? null);
  const pont = usePont();
  // Les Questions et les prétentions, lues en base : seulement si l'assistant a le Dossier.
  const f = useFormulaire(dossier, e?.questions_indisponibles === null).data;
  return (
    <VueLaterale aria-label={e ? `Envoi ${e.entreprise}` : "Envoi"} surPc={surPc}>
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Envoi</h2>
          {e && (
            <p className="text-sm text-muted-foreground">
              {e.entreprise} · {e.intitule}
            </p>
          )}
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
      {pont ? (
        e?.url && (
          <OuvrirDansUnOnglet dossier={dossier} url={e.url} pont={pont} ouverture={ouverture} />
        )
      ) : (
        <>
          {e?.url && (
            <a
              {...ouverture}
              href={e.url}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-4 flex items-center justify-center gap-2 rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground hover:bg-primary/90"
            >
              <ExternalLink className="size-4" aria-hidden />
              Ouvrir l'Offre
            </a>
          )}
          {e?.url && <OuvrirDansLeNavigateurSupervise dossier={dossier} />}
        </>
      )}
      {f?.ouvert && <PreRemplir dossier={dossier} pre={f.pre_remplissage} />}
      {e && <PdfsAJoindre dossier={dossier} pdfs={e.pdfs} />}
      {e && (
        <>
          <ChampsUsuelsDuProfil champs={e.champs_usuels} />
          {f && <Pretentions dossier={dossier} formulaire={f} />}
          <LettreEnTexte lettre={e.lettre_en_texte} />
          {e.questions_indisponibles !== null ? (
            <section aria-label="Questions de formulaire" className="mt-4">
              <h3 className="text-sm font-semibold">Questions de formulaire</h3>
              <p className="mt-1 text-sm text-muted-foreground">{e.questions_indisponibles}</p>
            </section>
          ) : (
            f && <QuestionsDeFormulaire dossier={dossier} formulaire={f} />
          )}
        </>
      )}
      {e &&
        (e.etat === "prete" ? (
          <JeLAiEnvoye dossier={dossier} sourceSuggeree={e.source_suggeree} />
        ) : (
          <p className="mt-6 text-sm font-medium">État : {LIBELLES_ETAT[e.etat]}</p>
        ))}
    </VueLaterale>
  );
}
