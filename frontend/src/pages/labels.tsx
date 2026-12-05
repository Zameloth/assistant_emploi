import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AnimatePresence } from "motion/react";
import { type Dispatch, type SetStateAction, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { QUERY_PC } from "@/components/onglets";
import { EnTeteOffre, TexteDeLOffre } from "@/components/tri/adequation";
import { CarteGlissante } from "@/components/tri/carte";
import {
  DialogueMotif,
  detail,
  type GesteEnAttente,
  type Motif,
  ToastAnnuler,
  useGestesDifferes,
} from "@/components/tri/gestes";
import { Jauge, ListeDePile, useClavierDePile } from "@/components/tri/pile";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

type Offre = components["schemas"]["OffreSansAvis"];
type Stratification = components["schemas"]["StratificationAffichee"];
type Accord = components["schemas"]["AccordAffiche"];

/** Le Label donné : go, ou no-go avec son motif facultatif. */
type GesteLabel = "go" | "no_go";

const LIBELLES: Record<GesteLabel, string> = { go: "Go", no_go: "No-go" };
const TOUCHES: Record<GesteLabel, string> = { go: "G", no_go: "N" };
const RACCOURCIS: Record<string, GesteLabel> = { g: "go", n: "no_go" };

const PIEGES: Record<string, string> = {
  esn_client_final: "ESN avec client final nommé",
  fourchette_experience: "Fourchette d'expérience",
  full_remote_hors_idf: "Full remote hors Île-de-France",
  senior_sans_chiffre: "Séniorité sans chiffre",
};

/** Écrit le Label dans le golden set du Dépôt emploi, par le service Dépôt. */
async function ecrireLabel({ offre, geste, motif }: GesteEnAttente<Offre, GesteLabel>) {
  const { error, response } = await api.POST("/api/labels/{offre_id}", {
    params: { path: { offre_id: offre.id } },
    body: { valeur: geste, ...motif },
  });
  if (!response.ok) throw new Error(detail(error, response.status));
}

/** L'Offre à juger : son texte entier, et rien de ce que l'assistant en pense. */
function Carte({ offre, onSwipe }: { offre: Offre; onSwipe?: (geste: GesteLabel) => void }) {
  return (
    <CarteGlissante
      nom={`${offre.entreprise} · ${offre.titre}`}
      onDroite={onSwipe && (() => onSwipe("go"))}
      onGauche={onSwipe && (() => onSwipe("no_go"))}
    >
      <EnTeteOffre offre={offre} alerte={false} />
      <TexteDeLOffre offre={offre} />
    </CarteGlissante>
  );
}

function BoutonsLabel({
  onGeste,
  avecRaccourcis,
}: {
  onGeste: (geste: GesteLabel) => void;
  avecRaccourcis: boolean;
}) {
  return (
    <div className="flex gap-2">
      {(["no_go", "go"] as const).map((geste) => (
        <button
          key={geste}
          type="button"
          aria-keyshortcuts={avecRaccourcis ? TOUCHES[geste] : undefined}
          onClick={() => onGeste(geste)}
          className={cn(
            "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted",
            geste === "go" && "bg-primary text-primary-foreground hover:bg-primary/90",
          )}
        >
          {LIBELLES[geste]}
        </button>
      ))}
    </div>
  );
}

function RapportDeStratification({ rapport }: { rapport: Stratification }) {
  const manquants = rapport.pieges_manquants.map((p) => PIEGES[p] ?? p).join(", ");
  return (
    <section
      aria-labelledby="titre-stratification"
      className="rounded-lg border border-border p-3 text-sm"
    >
      <h2 id="titre-stratification" className="sr-only">
        Stratification
      </h2>
      <ul className="flex flex-wrap gap-x-4 gap-y-1">
        <li>
          Go {rapport.go} / {rapport.cible_go}
        </li>
        <li>
          No-go {rapport.no_go} / {rapport.cible_no_go}
        </li>
        <li>
          Éliminées {rapport.eliminees} / {rapport.cible_eliminees}
        </li>
      </ul>
      <p className="mt-1 text-muted-foreground">
        Total des no-go (information) : {rapport.no_go_total}
      </p>
      <p className="mt-1 text-muted-foreground">
        Pièges : {rapport.avec_pieges} {rapport.avec_pieges > 1 ? "Offres" : "Offre"}
        {manquants && ` · Pièges manquants : ${manquants}`}
      </p>
    </section>
  );
}

/** La pile de la séance : les Offres encore sans Label. */
function pileDeLaSeance(initiale: Offre[], faits: GesteEnAttente<Offre, GesteLabel>[]): Offre[] {
  return initiale.filter((o) => !faits.some((f) => f.offre.id === o.id));
}

type Faits = GesteEnAttente<Offre, GesteLabel>[];

function Labellisation({
  pile: pileInitiale,
  faits,
  setFaits,
}: {
  pile: Offre[];
  /** Les Labels de la séance, gardés par la page : un détour par la Cohérence les conserve. */
  faits: Faits;
  setFaits: Dispatch<SetStateAction<Faits>>;
}) {
  const surPc = useMediaQuery(QUERY_PC);
  const queryClient = useQueryClient();
  const [choisie, setChoisie] = useState<number | null>(null);
  const [motifPour, setMotifPour] = useState<{
    suspendu: GesteEnAttente<Offre, GesteLabel>;
  } | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const gestes = useGestesDifferes<Offre, GesteLabel>({
    ecrire: ecrireLabel,
    onEcrit: () => void queryClient.invalidateQueries({ queryKey: ["labels"] }),
    onEchec: (attente, e) => {
      setFaits((f) => f.filter((x) => x !== attente));
      setChoisie(attente.offre.id);
      setErreur(`${attente.offre.entreprise} : ${e.message}`);
    },
  });

  const pile = pileDeLaSeance(pileInitiale, faits);
  const index = Math.max(
    0,
    pile.findIndex((o) => o.id === choisie),
  );
  const courante: Offre | undefined = pile[index];

  const faire = (offre: Offre, geste: GesteLabel) => {
    setErreur(null);
    const i = pile.findIndex((o) => o.id === offre.id);
    setChoisie((pile[i + 1] ?? pile[i - 1])?.id ?? null);
    const attente = { offre, geste };
    setFaits((f) => [...f, attente]);
    gestes.lancer(attente);
  };
  const annuler = () => {
    const annule = gestes.annuler();
    if (!annule) return;
    setFaits((f) => f.filter((x) => x !== annule));
    setChoisie(annule.offre.id);
  };
  const ajouterUnMotif = () => {
    const suspendu = gestes.suspendre();
    if (suspendu) setMotifPour({ suspendu });
  };
  const motifSaisi = (motif: Motif | undefined) => {
    if (!motifPour) return;
    const repris = { ...motifPour.suspendu, motif };
    setMotifPour(null);
    setFaits((f) => f.map((x) => (x === motifPour.suspendu ? repris : x)));
    gestes.lancer(repris);
  };
  const retourDuMotif = () => {
    if (motifPour) gestes.lancer(motifPour.suspendu);
    setMotifPour(null);
  };

  useClavierDePile({
    actif: surPc,
    bloque: motifPour !== null,
    pile,
    index,
    courante,
    onChoisir: (o) => setChoisie(o.id),
    raccourcis: RACCOURCIS,
    onGeste: faire,
  });

  return (
    <>
      <Jauge
        traitees={pileInitiale.length - pile.length}
        total={pileInitiale.length}
        nom="Progression de la labellisation"
      />
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      {courante ? (
        <div className={cn(surPc && "grid grid-cols-[16rem_1fr] items-start gap-4")}>
          {surPc && (
            <ListeDePile
              pile={pile}
              courante={courante}
              onChoisir={(o) => setChoisie(o.id)}
              detail={(o) => o.titre}
            />
          )}
          <div className="flex flex-col gap-3">
            <AnimatePresence mode="popLayout" initial={false}>
              <Carte
                key={courante.id}
                offre={courante}
                onSwipe={surPc ? undefined : (geste) => faire(courante, geste)}
              />
            </AnimatePresence>
            <BoutonsLabel avecRaccourcis={surPc} onGeste={(geste) => faire(courante, geste)} />
            {surPc && (
              <p className="text-xs text-muted-foreground">
                J / K : Offre suivante ou précédente · G : go · N : no-go
              </p>
            )}
          </div>
        </div>
      ) : (
        <p className="text-muted-foreground">Aucune Offre à labelliser.</p>
      )}
      {motifPour && (
        <DialogueMotif
          offre={motifPour.suspendu.offre}
          conseillee={false}
          titre={`Un motif pour le no-go de ${motifPour.suspendu.offre.entreprise} ?`}
          validation="No-go"
          onRetour={retourDuMotif}
          onEcarter={motifSaisi}
        />
      )}
      <ToastAnnuler
        attente={gestes.enAttente}
        onAnnuler={annuler}
        onAjouterMotif={ajouterUnMotif}
        libelles={LIBELLES}
        gesteSansMotif="no_go"
      />
    </>
  );
}

function Coherence() {
  const queryClient = useQueryClient();
  const coherence = useQuery({
    queryKey: ["labels", "coherence"],
    queryFn: async () => (await api.GET("/api/labels/coherence")).data ?? null,
    refetchOnWindowFocus: false,
  });
  const [erreur, setErreur] = useState<string | null>(null);
  const [enCours, setEnCours] = useState(false);
  const surPc = useMediaQuery(QUERY_PC);

  const offres = coherence.data?.offres ?? [];
  const courante: Offre | undefined = offres[0];

  const labelliser = async (offre: Offre, valeur: GesteLabel) => {
    if (enCours) return;
    setErreur(null);
    setEnCours(true);
    const { error, response } = await api.POST("/api/labels/coherence/{offre_id}", {
      params: { path: { offre_id: offre.id } },
      body: { valeur },
    });
    setEnCours(false);
    if (!response.ok) return setErreur(`${offre.entreprise} : ${detail(error, response.status)}`);
    await queryClient.invalidateQueries({ queryKey: ["labels", "coherence"] });
  };

  useClavierDePile({
    actif: surPc && !enCours,
    pile: offres,
    index: 0,
    courante,
    onChoisir: () => {},
    raccourcis: RACCOURCIS,
    onGeste: labelliser,
  });

  return (
    <>
      <p className="text-sm text-muted-foreground">
        Les Offres que tu as labellisées il y a au moins deux semaines, sans ton Label d'alors :
        ton accord avec toi-même est le plafond que le modèle peut espérer atteindre.
      </p>
      {coherence.data && <AccordAffichage accord={coherence.data.accord} />}
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      {courante ? (
        <div className="flex flex-col gap-3">
          <Carte key={courante.id} offre={courante} />
          <fieldset disabled={enCours} className="contents">
            <BoutonsLabel avecRaccourcis={surPc} onGeste={(geste) => labelliser(courante, geste)} />
          </fieldset>
        </div>
      ) : (
        coherence.data && (
          <p className="text-muted-foreground">
            Aucune Offre à re-labelliser pour l'instant : il faut des Labels vieux d'au moins deux
            semaines.
          </p>
        )
      )}
    </>
  );
}

function AccordAffichage({ accord }: { accord: Accord }) {
  if (accord.taux === null) return null;
  return (
    <p className="font-medium">
      Accord avec toi-même : {accord.identiques} sur {accord.total} ({Math.round(accord.taux * 100)}{" "}
      %)
    </p>
  );
}

type Mode = "labellisation" | "coherence";

/** Le chargement de la page : une seule lecture, dont la pile est figée pour la séance. */
export function PageLabels() {
  const [mode, setMode] = useState<Mode>("labellisation");
  const [faits, setFaits] = useState<Faits>([]);
  // Sans cache : revenir sur la page relit le golden set, donc la pile à jour.
  const labels = useQuery({
    queryKey: ["labels"],
    queryFn: async () => (await api.GET("/api/labels")).data ?? null,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  // La pile reste celle du premier chargement : les Labels de la séance s'y appliquent
  // localement (`faits`) ; le rapport, lui, suit chaque relecture.
  const [pile, setPile] = useState<Offre[] | null>(null);
  if (pile === null && labels.data) setPile(labels.data.pile);

  return (
    <section className="flex flex-col gap-4 p-4">
      <h1 className="text-2xl font-semibold">Labels</h1>
      <div role="group" aria-label="Mode" className="flex gap-2">
        {(
          [
            ["labellisation", "Labellisation"],
            ["coherence", "Cohérence"],
          ] as const
        ).map(([valeur, libelle]) => (
          <button
            key={valeur}
            type="button"
            aria-pressed={mode === valeur}
            onClick={() => setMode(valeur)}
            className={cn(
              "rounded-full border border-border px-3 py-1 text-sm",
              mode === valeur && "bg-primary text-primary-foreground",
            )}
          >
            {libelle}
          </button>
        ))}
      </div>
      {mode === "labellisation" ? (
        <>
          {labels.data && <RapportDeStratification rapport={labels.data.stratification} />}
          {labels.data && labels.data.illisibles.length > 0 && (
            <p className="text-sm text-destructive">
              Fichiers du golden set illisibles, ignorés : {labels.data.illisibles.join(", ")}
            </p>
          )}
          {pile && <Labellisation pile={pile} faits={faits} setFaits={setFaits} />}
        </>
      ) : (
        <Coherence />
      )}
    </section>
  );
}
