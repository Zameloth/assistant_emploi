import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AnimatePresence } from "motion/react";
import { useState } from "react";
import { api } from "@/api/client";
import { QUERY_PC } from "@/components/onglets";
import {
  AdequationDepliee,
  EnTeteOffre,
  type Offre,
  TexteDeLOffre,
} from "@/components/tri/adequation";
import {
  BoutonsGestes,
  DialogueMotif,
  demandeUnMotif,
  ecrireGeste,
  type Geste,
  type GesteEnAttente,
  type Motif,
  detail,
  ToastAnnuler,
  useGestesDifferes,
} from "@/components/tri/gestes";
import { CarteGlissante } from "@/components/tri/carte";
import { Jauge, ListeDePile, useClavierDePile } from "@/components/tri/pile";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

/** Le premier geste d'une Offre d'alerte à l'aveugle : son Label du golden set. */
type GesteAveugle = "go" | "no_go";
type GesteDuTri = Geste | GesteAveugle;

/** Les raccourcis clavier des gestes (J et K servent à se déplacer) ; G et N ne valent que sur
 * une Offre à l'aveugle, X, L et P que sur les autres. */
const RACCOURCIS: Record<string, GesteDuTri> = {
  x: "ecarter",
  l: "plus_tard",
  p: "postuler",
  g: "go",
  n: "no_go",
};

const LIBELLES_AVEUGLE: Record<GesteAveugle, string> = { go: "Go", no_go: "No-go" };

/** Écrit le Label du golden set d'une Offre d'alerte à l'aveugle, puis relit l'Adéquation que
 * l'API ne montrait pas jusque-là. */
async function labelliserALAveugle(
  offre: Offre,
  geste: GesteAveugle,
  motif?: Motif,
): Promise<Offre> {
  const ecrit = await api.POST("/api/labels/{offre_id}", {
    params: { path: { offre_id: offre.id } },
    body: { valeur: geste, ...motif },
  });
  if (!ecrit.response.ok) throw new Error(detail(ecrit.error, ecrit.response.status));
  const lue = await api.GET("/api/offres/{offre_id}", {
    params: { path: { offre_id: offre.id } },
  });
  if (!lue.data?.adequation) throw new Error(detail(lue.error, lue.response.status));
  return { ...offre, a_l_aveugle: false, adequation: lue.data.adequation };
}

function BoutonsAveugle({ onGeste, avecRaccourcis }: { onGeste: (geste: GesteAveugle) => void; avecRaccourcis: boolean }) {
  return (
    <div className="flex gap-2">
      {(["no_go", "go"] as const).map((geste) => (
        <button
          key={geste}
          type="button"
          aria-keyshortcuts={avecRaccourcis ? (geste === "go" ? "G" : "N") : undefined}
          onClick={() => onGeste(geste)}
          className={cn(
            "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted",
            geste === "go" && "bg-primary text-primary-foreground hover:bg-primary/90",
          )}
        >
          {LIBELLES_AVEUGLE[geste]}
        </button>
      ))}
    </div>
  );
}

function Carte({
  offre,
  avecTexte,
  onSwipe,
}: {
  offre: Offre;
  avecTexte: boolean;
  onSwipe?: (geste: GesteDuTri) => void;
}) {
  const { adequation } = offre;
  return (
    <CarteGlissante
      nom={`${offre.entreprise} · ${offre.titre}`}
      onDroite={onSwipe && (() => onSwipe(adequation ? "postuler" : "go"))}
      onGauche={onSwipe && (() => onSwipe(adequation ? "ecarter" : "no_go"))}
    >
      <EnTeteOffre offre={offre} alerte={adequation?.alerte_immediate ?? false} />
      {adequation && <AdequationDepliee adequation={adequation} />}
      {(avecTexte || !adequation) && <TexteDeLOffre offre={offre} />}
      <Link
        to="/offres/$id"
        params={{ id: String(offre.id) }}
        className="mt-3 inline-block text-sm text-primary underline"
      >
        Fiche de l'Offre
      </Link>
    </CarteGlissante>
  );
}

function PlusTard({ offres }: { offres: Offre[] }) {
  if (offres.length === 0) return null;
  return (
    <>
      <h2 id="titre-plus-tard" className="text-lg font-semibold">
        Plus tard
      </h2>
      <ul aria-labelledby="titre-plus-tard" className="flex flex-col gap-2">
        {offres.map((o) => (
          <li key={o.id}>
            <Link
              to="/offres/$id"
              params={{ id: String(o.id) }}
              className="block rounded-lg border border-border p-3 hover:bg-muted"
            >
              <span className="font-medium">{o.entreprise}</span>
              <span className="block text-sm text-muted-foreground">{o.titre}</span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}

/** La pile de la séance : les Offres encore sans geste, puis celles renvoyées une fois en fin de
 * pile par « Je vois plus tard ». Une seconde fois, l'Offre quitte la pile pour « Plus tard ». */
function pileDeLaSeance(pileInitiale: Offre[], faits: GesteEnAttente<Offre>[]): Offre[] {
  const gestesDe = (id: number) => faits.filter((f) => f.offre.id === id).map((f) => f.geste);
  const enTete = pileInitiale.filter((o) => gestesDe(o.id).length === 0);
  const enFin = faits
    .filter((f) => f.geste === "plus_tard" && gestesDe(f.offre.id).join() === "plus_tard")
    .map((f) => f.offre)
    .filter((o) => pileInitiale.some((p) => p.id === o.id));
  return [...enTete, ...enFin];
}

/** Le motif demandé avant le geste (Verdict « postuler »), ou ajouté depuis le toast. */
type DemandeDeMotif = { offre: Offre; suspendu?: GesteEnAttente<Offre>; aveugle?: boolean };

export function PageTri() {
  const surPc = useMediaQuery(QUERY_PC);
  const tri = useQuery({
    queryKey: ["tri"],
    queryFn: async () => (await api.GET("/api/tri")).data ?? null,
    // La pile reste celle du chargement : les gestes de la séance s'y appliquent localement.
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
  });
  const [faits, setFaits] = useState<GesteEnAttente<Offre>[]>([]);
  const [choisie, setChoisie] = useState<number | null>(null);
  const [motifPour, setMotifPour] = useState<DemandeDeMotif | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const gestes = useGestesDifferes<Offre>({
    ecrire: ecrireGeste,
    onEchec: (attente, e) => {
      setFaits((f) => f.filter((x) => x !== attente));
      setChoisie(attente.offre.id);
      setErreur(`${attente.offre.entreprise} : ${e.message}`);
    },
  });

  // Les Offres à l'aveugle dont Théo a donné le Label : leur Adéquation est maintenant lue.
  const [devoilees, setDevoilees] = useState<Record<number, Offre>>({});
  const [occupee, setOccupee] = useState(false);
  const pileInitiale = (tri.data?.pile ?? []).map((o) => devoilees[o.id] ?? o);
  const pile = pileDeLaSeance(pileInitiale, faits);
  const index = Math.max(
    0,
    pile.findIndex((o) => o.id === choisie),
  );
  const courante: Offre | undefined = pile[index];

  const faire = (offre: Offre, geste: Geste, motif?: Motif) => {
    setErreur(null);
    const i = pile.findIndex((o) => o.id === offre.id);
    setChoisie((pile[i + 1] ?? pile[i - 1])?.id ?? null);
    const attente = { offre, geste, motif };
    setFaits((f) => [...f, attente]);
    gestes.lancer(attente);
  };
  const labelliser = async (offre: Offre, geste: GesteAveugle, motif?: Motif) => {
    setErreur(null);
    setOccupee(true);
    try {
      const devoilee = await labelliserALAveugle(offre, geste, motif);
      setDevoilees((d) => ({ ...d, [offre.id]: devoilee }));
    } catch (e) {
      setErreur(`${offre.entreprise} : ${(e as Error).message}`);
    } finally {
      setOccupee(false);
    }
  };
  const demander = (offre: Offre, geste: GesteDuTri) => {
    if (geste === "go" || geste === "no_go") {
      // Les gestes de l'Offre à l'aveugle : le premier est le Label, les autres attendent.
      if (!offre.a_l_aveugle || occupee) return;
      return geste === "no_go" ? setMotifPour({ offre, aveugle: true }) : void labelliser(offre, "go");
    }
    if (offre.a_l_aveugle) return;
    return demandeUnMotif(offre.adequation?.verdict ?? null, geste)
      ? setMotifPour({ offre })
      : faire(offre, geste);
  };
  const annuler = () => {
    const annule = gestes.annuler();
    if (!annule) return;
    setFaits((f) => f.filter((x) => x !== annule));
    setChoisie(annule.offre.id);
  };
  const ajouterUnMotif = () => {
    const suspendu = gestes.suspendre();
    if (suspendu) setMotifPour({ offre: suspendu.offre, suspendu });
  };
  const motifSaisi = (motif: Motif | undefined) => {
    if (!motifPour) return;
    setMotifPour(null);
    const { offre, suspendu, aveugle } = motifPour;
    if (aveugle) return void labelliser(offre, "no_go", motif);
    if (!suspendu) return faire(offre, "ecarter", motif);
    const repris = { ...suspendu, motif };
    setFaits((f) => f.map((x) => (x === suspendu ? repris : x)));
    gestes.lancer(repris);
  };
  const retourDuMotif = () => {
    if (motifPour?.suspendu) gestes.lancer(motifPour.suspendu);
    setMotifPour(null);
  };

  useClavierDePile({
    bloque: motifPour !== null,
    pile,
    index,
    courante,
    onChoisir: (o) => setChoisie(o.id),
    raccourcis: RACCOURCIS,
    onGeste: demander,
  });

  const dernierGeste = (id: number) =>
    faits.filter((f) => f.offre.id === id).at(-1)?.geste;
  const plusTard = [
    ...(tri.data?.plus_tard ?? []),
    ...pileInitiale.filter((o) => dernierGeste(o.id) === "plus_tard"),
  ];

  return (
    <section className="flex flex-col gap-4 p-4">
      <h1 className="text-2xl font-semibold">Tri</h1>
      <Jauge traitees={pileInitiale.length - pile.length} total={pileInitiale.length} />
      {tri.data && (
        <p className="text-sm text-muted-foreground">
          {tri.data.nb_passer} à passer · {tri.data.nb_eliminees} éliminées
        </p>
      )}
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
              avant={(o) => o.adequation?.alerte_immediate && <span aria-hidden>⚡ </span>}
              detail={(o) => (
                <>
                  {o.titre}
                  {o.adequation?.score != null && ` · ${Math.round(o.adequation.score)}`}
                </>
              )}
            />
          )}
          <div className="flex flex-col gap-3">
            <AnimatePresence mode="popLayout" initial={false}>
              <Carte
                key={courante.id}
                offre={courante}
                avecTexte={surPc}
                onSwipe={surPc ? undefined : (geste) => demander(courante, geste)}
              />
            </AnimatePresence>
            {courante.a_l_aveugle ? (
              <BoutonsAveugle
                avecRaccourcis={surPc}
                onGeste={(geste) => demander(courante, geste)}
              />
            ) : (
              <BoutonsGestes
                avecRaccourcis={surPc}
                onGeste={(geste) => demander(courante, geste)}
              />
            )}
            {surPc && (
              <p className="text-xs text-muted-foreground">
                {courante.a_l_aveugle
                  ? "J / K : Offre suivante ou précédente · G : go · N : no-go"
                  : "J / K : Offre suivante ou précédente · X : pas intéressé · L : plus tard · P : je postule"}
              </p>
            )}
          </div>
        </div>
      ) : (
        tri.data && (
          <>
            <p className="text-muted-foreground">La pile est vide.</p>
            <PlusTard offres={plusTard} />
          </>
        )
      )}
      {motifPour && (
        <DialogueMotif
          offre={motifPour.offre}
          conseillee={motifPour.offre.adequation?.verdict === "postuler"}
          titre={
            motifPour.aveugle
              ? `Un motif pour le no-go de ${motifPour.offre.entreprise} ?`
              : undefined
          }
          validation={motifPour.aveugle ? "No-go" : undefined}
          onRetour={retourDuMotif}
          onEcarter={motifSaisi}
        />
      )}
      <ToastAnnuler
        attente={gestes.enAttente}
        onAnnuler={annuler}
        onAjouterMotif={ajouterUnMotif}
      />
    </section>
  );
}
