import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { AnimatePresence, motion, type PanInfo } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import { QUERY_PC } from "@/components/onglets";
import { AdequationDepliee, EnTeteOffre, type Offre } from "@/components/tri/adequation";
import {
  DialogueMotif,
  demandeUnMotif,
  type Geste,
  type GesteEnAttente,
  LIBELLES_GESTES,
  ToastAnnuler,
  useGestesDifferes,
} from "@/components/tri/gestes";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";

const BOUTON =
  "flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50";

/** Au-delà de ce déplacement horizontal (px), un swipe vaut geste. */
const SEUIL_SWIPE = 120;

/** Les raccourcis clavier des gestes (J et K servent à se déplacer). */
const RACCOURCIS: Record<string, Geste> = { x: "ecarter", l: "plus_tard", p: "postuler" };
const TOUCHES: Record<Geste, string> = { ecarter: "X", plus_tard: "L", postuler: "P" };

function Carte({
  offre,
  avecTexte,
  onSwipe,
}: {
  offre: Offre;
  avecTexte: boolean;
  onSwipe?: (geste: Geste) => void;
}) {
  const finDuGlisser = (_: unknown, info: PanInfo) => {
    if (info.offset.x > SEUIL_SWIPE) onSwipe?.("postuler");
    else if (info.offset.x < -SEUIL_SWIPE) onSwipe?.("ecarter");
  };
  return (
    <motion.article
      aria-label={`${offre.entreprise} · ${offre.titre}`}
      drag={onSwipe ? "x" : false}
      dragSnapToOrigin
      dragElastic={0.6}
      onDragEnd={finDuGlisser}
      initial={{ opacity: 0, scale: 0.97 }}
      animate={{ opacity: 1, scale: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.15 }}
      className={cn(
        "rounded-xl border border-border bg-background p-4 shadow-sm",
        onSwipe && "touch-pan-y cursor-grab active:cursor-grabbing",
      )}
    >
      <EnTeteOffre offre={offre} />
      <AdequationDepliee adequation={offre.adequation} />
      {avecTexte && offre.texte && (
        <section className="mt-4 border-t border-border pt-4">
          <h3 className="mb-2 font-semibold">Annonce</h3>
          <p className="whitespace-pre-line text-sm">{offre.texte}</p>
        </section>
      )}
      <Link
        to="/offres/$id"
        params={{ id: String(offre.id) }}
        className="mt-3 inline-block text-sm text-primary underline"
      >
        Fiche de l'Offre
      </Link>
    </motion.article>
  );
}

function Jauge({ traitees, total }: { traitees: number; total: number }) {
  return (
    <div
      role="progressbar"
      aria-label="Progression du Tri"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={traitees}
      aria-valuetext={`${traitees} sur ${total}`}
      className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
    >
      <div
        className="h-full bg-primary transition-all"
        style={{ width: total ? `${(traitees / total) * 100}%` : "0%" }}
      />
    </div>
  );
}

function Gestes({ onGeste, surPc }: { onGeste: (geste: Geste) => void; surPc: boolean }) {
  return (
    <div className="flex gap-2">
      {(["ecarter", "plus_tard", "postuler"] as const).map((geste) => (
        <button
          key={geste}
          type="button"
          className={cn(BOUTON, geste === "postuler" && "bg-primary text-primary-foreground")}
          aria-keyshortcuts={surPc ? TOUCHES[geste] : undefined}
          onClick={() => onGeste(geste)}
        >
          {LIBELLES_GESTES[geste]}
        </button>
      ))}
    </div>
  );
}

function ListeDePile({
  pile,
  courante,
  onChoisir,
}: {
  pile: Offre[];
  courante: Offre;
  onChoisir: (offre: Offre) => void;
}) {
  return (
    <ul aria-label="Pile" className="flex flex-col gap-1">
      {pile.map((o) => (
        <li key={o.id}>
          <button
            type="button"
            aria-current={o.id === courante.id ? "true" : undefined}
            onClick={() => onChoisir(o)}
            className={cn(
              "w-full rounded-md px-3 py-2 text-left hover:bg-muted",
              o.id === courante.id && "bg-muted font-medium",
            )}
          >
            {o.adequation.alerte_immediate && <span aria-hidden>⚡ </span>}
            {o.entreprise}
            <span className="block text-xs text-muted-foreground">
              {o.titre}
              {o.adequation.score !== null && ` · ${Math.round(o.adequation.score)}`}
            </span>
          </button>
        </li>
      ))}
    </ul>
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

/** Une frappe destinée à un champ de saisie n'est pas un raccourci. */
function dansUnChamp(cible: EventTarget | null): boolean {
  return (
    cible instanceof HTMLElement &&
    (cible.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(cible.tagName))
  );
}

export function PageTri() {
  const surPc = useMediaQuery(QUERY_PC);
  const tri = useQuery({
    queryKey: ["tri"],
    queryFn: async () => (await api.GET("/api/tri")).data ?? null,
    // La pile reste celle du chargement : les gestes de la séance s'y appliquent localement.
    staleTime: Number.POSITIVE_INFINITY,
    refetchOnWindowFocus: false,
  });
  const [faits, setFaits] = useState<GesteEnAttente[]>([]);
  const [choisie, setChoisie] = useState<number | null>(null);
  const [motifPour, setMotifPour] = useState<Offre | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);
  const gestes = useGestesDifferes({
    onEchec: (attente, e) => {
      setFaits((f) => f.filter((x) => x !== attente));
      setChoisie(attente.offre.id);
      setErreur(`${attente.offre.entreprise} : ${e.message}`);
    },
  });

  const pileInitiale = tri.data?.pile ?? [];
  const pile = pileInitiale.filter((o) => !faits.some((f) => f.offre.id === o.id));
  const index = Math.max(
    0,
    pile.findIndex((o) => o.id === choisie),
  );
  const courante: Offre | undefined = pile[index];

  const faire = (offre: Offre, geste: Geste, motif?: string) => {
    setErreur(null);
    const i = pile.findIndex((o) => o.id === offre.id);
    setChoisie((pile[i + 1] ?? pile[i - 1])?.id ?? null);
    const attente = { offre, geste, motif };
    setFaits((f) => [...f, attente]);
    gestes.lancer(attente);
  };
  const demander = (offre: Offre, geste: Geste) =>
    demandeUnMotif(offre, geste) ? setMotifPour(offre) : faire(offre, geste);
  const annuler = () => {
    const annule = gestes.annuler();
    if (!annule) return;
    setFaits((f) => f.filter((x) => x !== annule));
    setChoisie(annule.offre.id);
  };

  // L'écouteur est posé une fois ; il lit l'état du dernier rendu.
  const clavier = useRef<(e: KeyboardEvent) => void>(() => {});
  clavier.current = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey || motifPour || dansUnChamp(e.target)) return;
    const touche = e.key.toLowerCase();
    if (touche === "j" || touche === "k") {
      const voisine = pile[index + (touche === "j" ? 1 : -1)];
      if (voisine) setChoisie(voisine.id);
    } else if (courante && RACCOURCIS[touche]) {
      demander(courante, RACCOURCIS[touche]);
    } else {
      return;
    }
    e.preventDefault();
  };
  useEffect(() => {
    const ecouter = (e: KeyboardEvent) => clavier.current(e);
    window.addEventListener("keydown", ecouter);
    return () => window.removeEventListener("keydown", ecouter);
  }, []);

  const plusTard = [
    ...(tri.data?.plus_tard ?? []),
    ...faits.filter((f) => f.geste === "plus_tard").map((f) => f.offre),
  ];

  return (
    <section className="flex flex-col gap-4 p-4">
      <h1 className="text-2xl font-semibold">Tri</h1>
      <Jauge traitees={pileInitiale.length - pile.length} total={pileInitiale.length} />
      {tri.data && (
        <p className="text-sm text-muted-foreground">
          {tri.data.passer} à passer · {tri.data.eliminees} éliminées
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
            <ListeDePile pile={pile} courante={courante} onChoisir={(o) => setChoisie(o.id)} />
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
            <Gestes surPc={surPc} onGeste={(geste) => demander(courante, geste)} />
            {surPc && (
              <p className="text-xs text-muted-foreground">
                J / K : Offre suivante ou précédente · X : pas intéressé · L : plus tard · P : je
                postule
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
          offre={motifPour}
          onRetour={() => setMotifPour(null)}
          onEcarter={(motif) => {
            setMotifPour(null);
            faire(motifPour, "ecarter", motif || undefined);
          }}
        />
      )}
      <ToastAnnuler attente={gestes.enAttente} onAnnuler={annuler} />
    </section>
  );
}
