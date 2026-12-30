import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { QUERY_PC } from "@/components/onglets";
import { useMediaQuery } from "@/hooks/use-media-query";
import { cn } from "@/lib/utils";
import { detail } from "./gestes";
import { Jauge, useClavierDePile } from "./pile";

type Anonyme = components["schemas"]["ComparaisonAnonyme"];
type Devoilement = components["schemas"]["Devoilement"];
type Rapport = components["schemas"]["RapportAffiche"];
type Version = components["schemas"]["VersionAffichee"];
type Geste = components["schemas"]["Choix"]["choix"];
type Place = "a" | "b";

const GESTES: { geste: Geste; libelle: string; touche: string }[] = [
  { geste: "a", libelle: "Je préfère A", touche: "A" },
  { geste: "egalite", libelle: "Égalité", touche: "E" },
  { geste: "b", libelle: "Je préfère B", touche: "B" },
];
const RACCOURCIS: Record<string, Geste> = { a: "a", e: "egalite", b: "b" };
const ROLES = { ancienne: "Ancienne version", nouvelle: "Nouvelle version" };

const nomDeVersion = (v: Version) => `${v.prompt} · ${v.modele} · effort ${v.effort}`;

/** Deux rédactions pour une même Offre, à juger sans savoir quelle version de l'assistant a écrit
 * laquelle (#71) : l'API ne nomme les versions qu'après le choix. */
export function ComparaisonALAveugle() {
  const surPc = useMediaQuery(QUERY_PC);
  const queryClient = useQueryClient();
  const etat = useQuery({
    queryKey: ["labels", "comparaisons"],
    queryFn: async () => {
      const { data, error, response } = await api.GET("/api/labels/comparaisons");
      if (!data) throw new Error(detail(error, response.status));
      return data;
    },
    refetchOnWindowFocus: false,
  });
  // La paire jugée reste à l'écran avec ses versions, jusqu'à « Continuer ».
  const [jugee, setJugee] = useState<{
    comparaison: Anonyme;
    choix: Geste;
    versions: Devoilement;
  } | null>(null);
  const [enCours, setEnCours] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);

  const aJuger = jugee ? undefined : (etat.data?.courante ?? undefined);
  const affichee = jugee?.comparaison ?? aJuger;

  const choisir = async (comparaison: Anonyme, choix: Geste) => {
    if (enCours) return;
    setErreur(null);
    setEnCours(true);
    try {
      const { data, error, response } = await api.POST(
        "/api/labels/comparaisons/{comparaison_id}",
        {
          params: { path: { comparaison_id: comparaison.id } },
          body: { choix },
        },
      );
      if (data) setJugee({ comparaison, choix, versions: data });
      else setErreur(`${comparaison.entreprise} : ${detail(error, response.status)}`);
      // Même refusé : la paire a pu être jugée ailleurs.
      await queryClient.invalidateQueries({ queryKey: ["labels", "comparaisons"] });
    } catch {
      setErreur(`${comparaison.entreprise} : le serveur est injoignable`);
    } finally {
      setEnCours(false);
    }
  };

  useClavierDePile({
    actif: surPc && !enCours,
    pile: aJuger ? [aJuger] : [],
    index: 0,
    courante: aJuger,
    onChoisir: () => {},
    raccourcis: RACCOURCIS,
    onGeste: (comparaison, geste) => void choisir(comparaison, geste),
  });

  if (etat.error && !etat.data) {
    return (
      <p role="alert" className="text-sm text-destructive">
        {etat.error.message}
      </p>
    );
  }
  if (!etat.data) return null;
  return (
    <>
      <p className="text-sm text-muted-foreground">
        Deux versions de l'assistant ont rédigé pour la même Offre, dans un ordre tiré au sort.
        Leurs noms n'apparaissent qu'après ton choix.
      </p>
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      {etat.data.total > 0 && (
        <Jauge
          traitees={etat.data.faites}
          total={etat.data.total}
          nom="Progression des Comparaisons"
        />
      )}
      {affichee ? (
        <>
          <OffreEnResume comparaison={affichee} />
          <div className="grid gap-4 md:grid-cols-2">
            {(["a", "b"] as const).map((place) => (
              <Redaction
                key={place}
                place={place}
                redaction={affichee[place]}
                version={jugee?.versions[place]}
                choisie={jugee?.choix === place}
              />
            ))}
          </div>
          {jugee ? (
            <button
              type="button"
              onClick={() => setJugee(null)}
              className="rounded-md bg-primary px-3 py-2 text-sm text-primary-foreground hover:bg-primary/90"
            >
              Continuer
            </button>
          ) : (
            <div className="flex gap-2">
              {GESTES.map(({ geste, libelle, touche }) => (
                <button
                  key={geste}
                  type="button"
                  disabled={enCours}
                  aria-keyshortcuts={surPc ? touche : undefined}
                  onClick={() => void choisir(affichee, geste)}
                  className="flex-1 rounded-md border border-border px-3 py-2 text-sm hover:bg-muted disabled:opacity-50"
                >
                  {libelle}
                </button>
              ))}
            </div>
          )}
          {surPc && !jugee && (
            <p className="text-xs text-muted-foreground">A : A · E : égalité · B : B</p>
          )}
        </>
      ) : (
        <p className="text-muted-foreground">Aucune Comparaison à juger.</p>
      )}
      {etat.data.illisibles.length > 0 && (
        <p className="text-sm text-destructive">
          Fichiers de Comparaisons illisibles, ignorés : {etat.data.illisibles.join(", ")}
        </p>
      )}
      {/* Pendant un jugement, les rapports des séries passées attendent : ils nomment des versions. */}
      {!aJuger && etat.data.rapports.map((r) => <RapportDeSerie key={r.serie} rapport={r} />)}
    </>
  );
}

function OffreEnResume({ comparaison }: { comparaison: Anonyme }) {
  return (
    <section aria-label="Offre" className="rounded-lg border border-border p-3 text-sm">
      <h2 className="font-medium">
        {comparaison.entreprise} · {comparaison.intitule}
      </h2>
      <p className="text-muted-foreground">{comparaison.lieu}</p>
      <details key={comparaison.id} className="mt-2">
        <summary className="cursor-pointer text-muted-foreground">Texte de l'Offre</summary>
        <p className="mt-1 whitespace-pre-wrap">{comparaison.texte}</p>
      </details>
    </section>
  );
}

function Redaction({
  place,
  redaction,
  version,
  choisie,
}: {
  place: Place;
  redaction: Anonyme["a"];
  /** Absente jusqu'au choix. */
  version: Devoilement["a"] | undefined;
  choisie: boolean;
}) {
  const titre = place.toUpperCase();
  return (
    <section
      aria-labelledby={`redaction-${place}`}
      className={cn(
        "flex flex-col gap-3 rounded-lg border border-border p-4",
        choisie && "border-primary",
      )}
    >
      <h2 id={`redaction-${place}`} className="text-lg font-semibold">
        {titre}
      </h2>
      {version && (
        <p className="text-sm font-medium">
          {ROLES[version.role]} · {nomDeVersion(version)}
          {choisie && " · ton choix"}
        </p>
      )}
      <div>
        <h3 className="text-sm text-muted-foreground">Accroche du CV</h3>
        <p>{redaction.accroche}</p>
      </div>
      <div>
        <h3 className="text-sm text-muted-foreground">Motivation</h3>
        <p className="leading-relaxed">{redaction.motivation}</p>
      </div>
    </section>
  );
}

const compte = (n: number, singulier: string) => `${n} ${singulier}${n > 1 ? "s" : ""}`;

/** Le bilan d'une série terminée et la règle des 50 %, calculée par l'API. */
function RapportDeSerie({ rapport }: { rapport: Rapport }) {
  const { gagnees, nulles, perdues, manquantes, remplace } = rapport;
  const part = Math.round((100 * (gagnees + nulles)) / (gagnees + nulles + perdues));
  return (
    <article
      aria-label={`Série ${rapport.serie}`}
      className="rounded-lg border border-border p-3 text-sm"
    >
      <h2 className="font-medium">Série {rapport.serie}</h2>
      <p className="text-muted-foreground">
        Ancienne : {nomDeVersion(rapport.ancienne)}
        <br />
        Nouvelle : {nomDeVersion(rapport.nouvelle)}
      </p>
      <p className="mt-1">
        {compte(gagnees, "gagnée")} · {compte(nulles, "égalité")} · {compte(perdues, "perdue")}
        {manquantes > 0 && ` · ${compte(manquantes, "manquante")}`}
      </p>
      <p>{part} % gagnées ou à égalité (il en faut au moins 50 %)</p>
      <p className="mt-1 font-medium">
        {remplace === null
          ? "Pas de décision : les Comparaisons manquantes pourraient la changer."
          : remplace
            ? "La nouvelle version remplace l'ancienne."
            : "L'ancienne version reste en place."}
      </p>
    </article>
  );
}
