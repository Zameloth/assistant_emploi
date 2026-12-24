import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AnimatePresence } from "motion/react";
import { useState } from "react";
import { api } from "@/api/client";
import { QUERY_PC } from "@/components/onglets";
import {
  AdequationDepliee,
  couleurDuVerdict,
  EnTeteOffre,
  type Offre,
  PastilleVerdict,
  TexteDeLOffre,
} from "@/components/tri/adequation";
import { CarteGlissante } from "@/components/tri/carte";
import { DatePublication } from "@/components/tri/publication";
import {
  BoutonsGestes,
  DialogueMotif,
  demandeUnMotif,
  detail,
  ecrireGeste,
  type Geste,
  type GesteEnAttente,
  LIBELLES_GESTES,
  type Motif,
  ToastAnnuler,
  useGestesDifferes,
} from "@/components/tri/gestes";
import {
  BoutonsLabel,
  ecrireLabel,
  type GesteLabel,
  LabelRefuse,
  LIBELLES_LABEL,
  RACCOURCIS_LABEL,
} from "@/components/tri/labels";
import { dispositionDePile, Jauge, ListeDePile, useClavierDePile } from "@/components/tri/pile";
import { useMediaQuery } from "@/hooks/use-media-query";

/** Un geste du Tri : ceux de l'Offre ordinaire, ou le Label go / no-go d'une Offre d'alerte à
 * l'aveugle (son premier geste). */
type GesteDuTri = Geste | GesteLabel;

const estUnLabel = (geste: GesteDuTri): geste is GesteLabel => geste === "go" || geste === "no_go";

/** Les raccourcis clavier des gestes (J et K servent à se déplacer) ; G et N ne valent que sur
 * une Offre à l'aveugle, X, L et P que sur les autres. */
const RACCOURCIS: Record<string, GesteDuTri> = {
  x: "ecarter",
  l: "plus_tard",
  p: "postuler",
  ...RACCOURCIS_LABEL,
};

const TOUCHES_DU_TRI =
  "J / K : Offre suivante ou précédente · X : pas intéressé · L : plus tard · P : je postule";

const LIBELLES: Record<GesteDuTri, string> = { ...LIBELLES_GESTES, ...LIBELLES_LABEL };

/** Écrit le geste : le Label du golden set pour une Offre à l'aveugle (un 409 veut dire qu'il est
 * déjà écrit : l'Offre doit alors se dévoiler, pas rester bloquée), sinon le geste du Tri. */
async function ecrire(attente: GesteEnAttente<Offre, GesteDuTri>): Promise<void> {
  const { geste } = attente;
  if (!estUnLabel(geste)) return ecrireGeste({ ...attente, geste });
  try {
    await ecrireLabel({ ...attente, geste });
  } catch (e) {
    if (!(e instanceof LabelRefuse && e.statut === 409)) throw e;
  }
}

/** L'Offre dévoilée : celle de la pile, avec l'Adéquation que l'API ne montrait pas jusque-là. */
async function devoilee(offre: Offre): Promise<Offre> {
  const lue = await api.GET("/api/offres/{offre_id}", {
    params: { path: { offre_id: offre.id } },
  });
  if (!lue.data?.adequation) throw new Error(detail(lue.error, lue.response.status));
  return { ...offre, a_l_aveugle: false, adequation: lue.data.adequation };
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
  const { adequation, a_l_aveugle: aLAveugle } = offre;
  return (
    <CarteGlissante
      nom={`${offre.entreprise} · ${offre.titre}`}
      onDroite={onSwipe && (() => onSwipe(aLAveugle ? "go" : "postuler"))}
      onGauche={onSwipe && (() => onSwipe(aLAveugle ? "no_go" : "ecarter"))}
    >
      <EnTeteOffre offre={offre} alerte={(!aLAveugle && adequation?.alerte_immediate) || false} />
      <DatePublication offre={offre} />
      {adequation && !aLAveugle && <AdequationDepliee adequation={adequation} />}
      {(avecTexte || aLAveugle) && <TexteDeLOffre offre={offre} />}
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
              <DatePublication offre={o} />
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}

/** La pile de la séance : les Offres encore sans geste, puis celles renvoyées une fois en fin de
 * pile par « Je vois plus tard ». Une seconde fois, l'Offre quitte la pile pour « Plus tard ». */
function pileDeLaSeance(
  pileInitiale: Offre[],
  faits: GesteEnAttente<Offre, GesteDuTri>[],
): Offre[] {
  const gestesDe = (id: number) => faits.filter((f) => f.offre.id === id).map((f) => f.geste);
  const enTete = pileInitiale.filter((o) => gestesDe(o.id).length === 0);
  const enFin = faits
    .filter((f) => f.geste === "plus_tard" && gestesDe(f.offre.id).join() === "plus_tard")
    .map((f) => f.offre)
    .filter((o) => pileInitiale.some((p) => p.id === o.id));
  return [...enTete, ...enFin];
}

/** Le motif demandé avant le geste (Verdict « postuler »), ou ajouté depuis le toast. */
type DemandeDeMotif = { offre: Offre; suspendu?: GesteEnAttente<Offre, GesteDuTri> };

export function PageTri() {
  const surPc = useMediaQuery(QUERY_PC);
  const disposition = dispositionDePile(surPc);
  const tri = useQuery({
    queryKey: ["tri"],
    queryFn: async () => (await api.GET("/api/tri")).data ?? null,
    // La pile reste celle du chargement : les gestes de la séance s'y appliquent localement.
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
  });
  const [faits, setFaits] = useState<GesteEnAttente<Offre, GesteDuTri>[]>([]);
  const [choisie, setChoisie] = useState<number | null>(null);
  const [motifPour, setMotifPour] = useState<DemandeDeMotif | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  // Les Offres à l'aveugle dont l'utilisateur a donné le Label : leur Adéquation est maintenant lue.
  const [devoilees, setDevoilees] = useState<Record<number, Offre>>({});
  const gestes = useGestesDifferes<Offre, GesteDuTri>({
    ecrire,
    onEcrit: (attente) => {
      if (!estUnLabel(attente.geste)) return;
      devoilee(attente.offre).then(
        (offre) => setDevoilees((d) => ({ ...d, [offre.id]: offre })),
        (e: Error) => setErreur(`${attente.offre.entreprise} : ${e.message}`),
      );
    },
    onEchec: (attente, e) => {
      setFaits((f) => f.filter((x) => x !== attente));
      setChoisie(attente.offre.id);
      setErreur(`${attente.offre.entreprise} : ${e.message}`);
    },
  });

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
  const demander = (offre: Offre, geste: GesteDuTri) => {
    // Une Offre à l'aveugle n'a pour premier geste que son Label ; les autres, ceux du Tri.
    if (estUnLabel(geste) !== offre.a_l_aveugle) return;
    if (estUnLabel(geste)) {
      // Un Label est définitif : un second geste pendant le délai remplace le premier au lieu de
      // l'écrire (le 409 du second serait avalé, et le golden set garderait le premier).
      if (gestes.enAttente?.offre.id === offre.id) gestes.annuler();
      return gestes.lancer({ offre, geste });
    }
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
    const { offre, suspendu } = motifPour;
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

  const pourUnLabel = motifPour?.suspendu !== undefined && estUnLabel(motifPour.suspendu.geste);
  const dernierGeste = (id: number) => faits.filter((f) => f.offre.id === id).at(-1)?.geste;
  const plusTard = [
    ...(tri.data?.plus_tard ?? []),
    ...pileInitiale.filter((o) => dernierGeste(o.id) === "plus_tard"),
  ];

  return (
    <section className={disposition.cadre}>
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
        <div className={disposition.grille}>
          {surPc && (
            <ListeDePile
              pile={pile}
              courante={courante}
              onChoisir={(o) => setChoisie(o.id)}
              avant={(o) =>
                !o.a_l_aveugle && o.adequation?.alerte_immediate && <span aria-hidden>⚡ </span>
              }
              detail={(o) => (
                <>
                  <PastilleVerdict offre={o} />
                  {o.titre}
                  {!o.a_l_aveugle && o.adequation?.score != null && (
                    <>
                      {" · "}
                      <span className={couleurDuVerdict(o)}>{Math.round(o.adequation.score)}</span>
                    </>
                  )}
                </>
              )}
            />
          )}
          <div data-defilement="carte" className={disposition.carte}>
            <AnimatePresence mode="popLayout" initial={false}>
              <Carte
                key={courante.id}
                offre={courante}
                avecTexte={surPc}
                onSwipe={surPc ? undefined : (geste) => demander(courante, geste)}
              />
            </AnimatePresence>
            {courante.a_l_aveugle ? (
              <BoutonsLabel
                avecRaccourcis={surPc}
                desactives={gestes.enAttente?.offre.id === courante.id}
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
                  : TOUCHES_DU_TRI}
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
            pourUnLabel ? `Un motif pour le no-go de ${motifPour?.offre.entreprise} ?` : undefined
          }
          validation={pourUnLabel ? "No-go" : undefined}
          onRetour={retourDuMotif}
          onEcarter={motifSaisi}
        />
      )}
      <ToastAnnuler
        attente={gestes.enAttente}
        onAnnuler={annuler}
        onAjouterMotif={ajouterUnMotif}
        libelles={LIBELLES}
        gesteSansMotif={["ecarter", "no_go"]}
      />
    </section>
  );
}
