import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AnimatePresence } from "motion/react";
import { useState } from "react";
import { api } from "@/api/client";
import { QUERY_PC } from "@/components/onglets";
import { GestesDeLecture, TexteACompleter } from "@/components/tri/a-lire";
import {
  ecrireALAveugle,
  type GesteALAveugle,
  GestesALAveugle,
  gestePermis,
  LIBELLES_A_L_AVEUGLE,
  sansTexteALAveugle,
} from "@/components/tri/a-l-aveugle";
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
import { LabelRefuse, RACCOURCIS_LABEL } from "@/components/tri/labels";
import { dispositionDePile, Jauge, ListeDePile, useClavierDePile } from "@/components/tri/pile";
import { useMediaQuery } from "@/hooks/use-media-query";

/** Un geste du Tri : ceux de l'Offre ordinaire, ou le premier geste d'une Offre à l'aveugle (son
 * Label go / no-go ou, sans texte complet, « Texte indisponible »). */
type GesteDuTri = Geste | GesteALAveugle;

const estALAveugle = (geste: GesteDuTri): geste is GesteALAveugle => geste in LIBELLES_A_L_AVEUGLE;

/** Les raccourcis clavier des gestes (J et K servent à se déplacer) ; G et N ne valent que sur
 * une Offre à l'aveugle, X, L et P que sur les autres. */
const RACCOURCIS: Record<string, GesteDuTri> = {
  x: "ecarter",
  l: "plus_tard",
  p: "postuler",
  ...RACCOURCIS_LABEL,
};

/** Ce que la page parcourt : la pile, ou sa file « À lire ». */
export type VueDuTri = "pile" | "a_lire";

/** Ce que chaque vue permet sur une Offre ordinaire. Dans la file « À lire », on ne fait qu'ouvrir,
 * passer ou écarter. */
const GESTES_DE_LA_VUE: Record<
  VueDuTri,
  { gestes: readonly Geste[]; raccourcis: Record<string, GesteDuTri>; touches: string }
> = {
  pile: {
    gestes: ["ecarter", "plus_tard", "postuler"],
    raccourcis: RACCOURCIS,
    touches:
      "J / K : Offre suivante ou précédente · X : pas intéressé · L : plus tard · P : je postule",
  },
  a_lire: {
    gestes: ["ecarter"],
    raccourcis: { x: "ecarter" },
    touches: "J / K : Offre suivante ou précédente · X : pas intéressé",
  },
};

const LIBELLES: Record<GesteDuTri, string> = { ...LIBELLES_GESTES, ...LIBELLES_A_L_AVEUGLE };

/** Écrit le geste : pour une Offre à l'aveugle, son Label du golden set (un 409 veut dire qu'il est
 * déjà écrit : l'Offre doit alors se dévoiler, pas rester bloquée) ou sa sortie, sinon le geste du
 * Tri. */
async function ecrire(attente: GesteEnAttente<Offre, GesteDuTri>): Promise<void> {
  const { geste } = attente;
  if (!estALAveugle(geste)) return ecrireGeste({ ...attente, geste });
  try {
    await ecrireALAveugle({ ...attente, geste });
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
  gestes,
  onSwipe,
}: {
  offre: Offre;
  avecTexte: boolean;
  /** Les gestes de la vue : sans « Je postule », pas de swipe à droite. */
  gestes: readonly Geste[];
  onSwipe?: (geste: GesteDuTri) => void;
}) {
  const { adequation, a_l_aveugle: aLAveugle } = offre;
  const glissable = onSwipe && !sansTexteALAveugle(offre) ? onSwipe : undefined;
  return (
    <CarteGlissante
      nom={`${offre.entreprise} · ${offre.titre}`}
      onDroite={
        glissable && (aLAveugle || gestes.includes("postuler"))
          ? () => glissable(aLAveugle ? "go" : "postuler")
          : undefined
      }
      onGauche={glissable && (() => glissable(aLAveugle ? "no_go" : "ecarter"))}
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

/** L'Offre choisie, et son rang : si elle quitte la liste (une Offre lue), celle qui prend sa place
 * devient la courante. */
type Choix = { id: number | null; rang: number };

const AU_DEBUT: Choix = { id: null, rang: 0 };

export function PageTri({ vue }: { vue: VueDuTri }) {
  const surPc = useMediaQuery(QUERY_PC);
  const disposition = dispositionDePile(surPc);
  const queryClient = useQueryClient();
  const tri = useQuery({
    queryKey: ["tri"],
    queryFn: async () => (await api.GET("/api/tri")).data ?? null,
    // La pile reste celle du chargement : les gestes de la séance s'y appliquent localement.
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
  });
  const [faits, setFaits] = useState<GesteEnAttente<Offre, GesteDuTri>[]>([]);
  const [choix, setChoix] = useState<Record<VueDuTri, Choix>>({ pile: AU_DEBUT, a_lire: AU_DEBUT });
  const choisir = (id: number | null, rang = 0) => setChoix((c) => ({ ...c, [vue]: { id, rang } }));
  const [motifPour, setMotifPour] = useState<DemandeDeMotif | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  /** Range l'Offre dévoilée dans la pile en cache : elle l'est encore si l'on quitte le Tri et que
   * l'on y revient. Relire la pile en ferait partir une Offre « passer » avant qu'on la voie. */
  const montrer = (offre: Offre) =>
    queryClient.setQueryData<typeof tri.data>(
      ["tri"],
      (lu) => lu && { ...lu, pile: lu.pile.map((o) => (o.id === offre.id ? offre : o)) },
    );
  /** Défait un geste annulé ou refusé : l'Offre redevient la courante, dans la file aussi si elle en
   * est, à sa place. */
  const reprendre = (defait: GesteEnAttente<Offre, GesteDuTri>) => {
    const { id } = defait.offre;
    const restants = faits.filter((f) => f !== defait);
    setFaits((f) => f.filter((x) => x !== defait));
    const rang = (tri.data?.a_lire ?? [])
      .filter((a) => !restants.some((f) => f.offre.id === a))
      .indexOf(id);
    setChoix((c) => ({
      pile: { id, rang: 0 },
      a_lire: rang >= 0 ? { id, rang } : c.a_lire,
    }));
  };
  const gestes = useGestesDifferes<Offre, GesteDuTri>({
    ecrire,
    onEcrit: (attente) => {
      if (!estALAveugle(attente.geste)) return;
      devoilee(attente.offre).then(montrer, (e: Error) =>
        setErreur(`${attente.offre.entreprise} : ${e.message}`),
      );
    },
    onEchec: (attente, e) => {
      reprendre(attente);
      // L'Offre a changé ailleurs (un texte posé, une sortie déjà faite) : sa carte aussi.
      if (attente.geste === "texte_indisponible")
        void queryClient.invalidateQueries({ queryKey: ["tri"] });
      setErreur(`${attente.offre.entreprise} : ${e.message}`);
    },
  });

  const pileInitiale = tri.data?.pile ?? [];
  const pile = pileDeLaSeance(pileInitiale, faits);
  const parId = new Map(pileInitiale.map((o) => [o.id, o]));
  const aLire = (tri.data?.a_lire ?? [])
    .filter((id) => !faits.some((f) => f.offre.id === id))
    .flatMap((id) => parId.get(id) ?? []);
  const enLecture = vue === "a_lire";
  const { gestes: gestesDeLaVue, raccourcis, touches } = GESTES_DE_LA_VUE[vue];
  const parcourue = enLecture ? aLire : pile;
  const rangChoisi = parcourue.findIndex((o) => o.id === choix[vue].id);
  const index =
    rangChoisi >= 0 ? rangChoisi : Math.max(0, Math.min(choix[vue].rang, parcourue.length - 1));
  const courante: Offre | undefined = parcourue[index];
  const allerA = (rang: number) => choisir(parcourue[rang]?.id ?? null, rang);

  const faire = (offre: Offre, geste: Geste, motif?: Motif) => {
    setErreur(null);
    const i = parcourue.findIndex((o) => o.id === offre.id);
    choisir((parcourue[i + 1] ?? parcourue[i - 1])?.id ?? null, i);
    const attente = { offre, geste, motif };
    setFaits((f) => [...f, attente]);
    gestes.lancer(attente);
  };
  const demander = (offre: Offre, geste: GesteDuTri) => {
    // Une Offre à l'aveugle n'a pour premier geste que le sien ; les autres, ceux du Tri.
    if (estALAveugle(geste) !== offre.a_l_aveugle) return;
    if (estALAveugle(geste)) {
      if (!gestePermis(offre, geste)) return;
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
    reprendre(annule);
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
    pile: parcourue,
    index,
    courante,
    onChoisir: (o) => allerA(parcourue.indexOf(o)),
    raccourcis,
    onGeste: demander,
  });

  const pourUnLabel = motifPour?.suspendu !== undefined && motifPour.suspendu.geste === "no_go";
  const dernierGeste = (id: number) => faits.filter((f) => f.offre.id === id).at(-1)?.geste;
  const plusTard = [
    ...(tri.data?.plus_tard ?? []),
    ...pileInitiale.filter((o) => dernierGeste(o.id) === "plus_tard"),
  ];

  return (
    <section className={disposition.cadre}>
      <h1 className="text-2xl font-semibold">Tri</h1>
      {enLecture ? (
        <div className="flex items-baseline justify-between gap-3">
          <h2 className="text-lg font-semibold">À lire</h2>
          <Link to="/tri" className="text-sm text-primary underline">
            Retour à la pile
          </Link>
        </div>
      ) : (
        <>
          <Jauge traitees={pileInitiale.length - pile.length} total={pileInitiale.length} />
          {tri.data && (
            <div className="flex items-baseline justify-between gap-3 text-sm">
              <p className="text-muted-foreground">
                {tri.data.nb_passer} à passer · {tri.data.nb_eliminees} éliminées
              </p>
              <Link to="/tri" search={{ file: "a_lire" }} className="text-primary underline">
                À lire : {aLire.length}
              </Link>
            </div>
          )}
        </>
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
              nom={enLecture ? "À lire" : undefined}
              pile={parcourue}
              courante={courante}
              onChoisir={(o) => allerA(parcourue.indexOf(o))}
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
                gestes={gestesDeLaVue}
                onSwipe={surPc ? undefined : (geste) => demander(courante, geste)}
              />
            </AnimatePresence>
            {!enLecture && !sansTexteALAveugle(courante) && <TexteACompleter offre={courante} />}
            {enLecture && (
              <GestesDeLecture
                offre={courante}
                rang={index}
                total={parcourue.length}
                onSuivante={() => allerA((index + 1) % parcourue.length)}
              />
            )}
            {courante.a_l_aveugle ? (
              <GestesALAveugle
                offre={courante}
                avecRaccourcis={surPc}
                desactives={gestes.enAttente?.offre.id === courante.id}
                onGeste={(geste) => demander(courante, geste)}
              />
            ) : (
              <BoutonsGestes
                gestes={gestesDeLaVue}
                avecRaccourcis={surPc}
                onGeste={(geste) => demander(courante, geste)}
              />
            )}
            {surPc && (
              <p className="text-xs text-muted-foreground">
                {sansTexteALAveugle(courante)
                  ? "J / K : Offre suivante ou précédente"
                  : courante.a_l_aveugle
                    ? "J / K : Offre suivante ou précédente · G : go · N : no-go"
                    : touches}
              </p>
            )}
          </div>
        </div>
      ) : (
        tri.data &&
        (enLecture ? (
          <p className="text-muted-foreground">Aucune Offre à lire.</p>
        ) : (
          <>
            <p className="text-muted-foreground">La pile est vide.</p>
            <PlusTard offres={plusTard} />
          </>
        ))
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
