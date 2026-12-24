import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { detail } from "./gestes";

type OffreAPieges = components["schemas"]["OffreAPieges"];
type Piege = OffreAPieges["pieges"][number];

/** Les pièges du Protocole d'évaluation du matching, dans son ordre. */
export const PIEGES: Record<Piege, string> = {
  esn_client_final: "ESN avec client final nommé",
  fourchette_experience: "Fourchette d'expérience",
  full_remote_hors_idf: "Full remote hors Île-de-France",
  senior_sans_chiffre: "Séniorité sans chiffre",
};
const ORDRE = Object.keys(PIEGES) as Piege[];

/** Les Offres déjà labellisées, pour y cocher les pièges que porte leur texte (#108). Ni Label,
 * ni score, ni Verdict : le mode cohérence re-présente ces Offres à l'aveugle. */
export function PiegesDuGoldenSet() {
  const queryClient = useQueryClient();
  const pieges = useQuery({
    queryKey: ["labels", "pieges"],
    queryFn: async () => (await api.GET("/api/labels/pieges")).data ?? null,
    refetchOnWindowFocus: false,
  });
  const [toutes, setToutes] = useState(false);
  const [enAttente, setEnAttente] = useState<{ id: string; pieges: Piege[] } | null>(null);
  const [erreur, setErreur] = useState<string | null>(null);

  const offres = pieges.data?.offres ?? [];
  const affichees = toutes
    ? offres
    : offres.filter((o) => o.indices.length > 0 || o.pieges.length > 0);

  const marquer = async (offre: OffreAPieges, piege: Piege, coche: boolean) => {
    if (enAttente) return;
    setErreur(null);
    const voulus = ORDRE.filter((p) => (p === piege ? coche : offre.pieges.includes(p)));
    setEnAttente({ id: offre.id, pieges: voulus });
    try {
      const { error, response } = await api.PUT("/api/labels/pieges/{id_golden}", {
        params: { path: { id_golden: offre.id } },
        body: { pieges: voulus },
      });
      if (!response.ok) setErreur(`${offre.entreprise} : ${detail(error, response.status)}`);
      // Relit les pièges et le rapport de stratification avant de lâcher la case.
      else await queryClient.invalidateQueries({ queryKey: ["labels"] });
    } catch {
      setErreur(`${offre.entreprise} : le serveur est injoignable`);
    } finally {
      setEnAttente(null);
    }
  };

  if (!pieges.data) return null;
  return (
    <>
      <p className="text-sm text-muted-foreground">
        Coche les pièges du Protocole que porte le texte de chaque Offre labellisée. Les candidates
        sont repérées par des règles, sans LLM : une aide, c'est toi qui coches.
      </p>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={toutes} onChange={(e) => setToutes(e.target.checked)} />
        Toutes les Offres labellisées ({offres.length}), pas seulement les candidates et les
        marquées
      </label>
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      {affichees.length === 0 ? (
        <p className="text-muted-foreground">Aucune candidate ni Offre marquée.</p>
      ) : (
        <ul className="flex flex-col gap-3">
          {affichees.map((offre) => (
            <li key={offre.id}>
              <CartePieges
                offre={offre}
                marques={enAttente?.id === offre.id ? enAttente.pieges : offre.pieges}
                occupee={enAttente !== null}
                onMarquer={(piege, coche) => void marquer(offre, piege, coche)}
              />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function CartePieges({
  offre,
  marques,
  occupee,
  onMarquer,
}: {
  offre: OffreAPieges;
  marques: Piege[];
  occupee: boolean;
  onMarquer: (piege: Piege, coche: boolean) => void;
}) {
  const nom = `${offre.entreprise} · ${offre.intitule}`;
  return (
    <article aria-label={nom} className="rounded-lg border border-border p-3 text-sm">
      <h2 className="font-medium">{nom}</h2>
      <p className="text-muted-foreground">{offre.lieu}</p>
      <fieldset disabled={occupee} className="mt-2 flex flex-col gap-1">
        <legend className="sr-only">Pièges de {nom}</legend>
        {ORDRE.map((piege) => {
          const indice = offre.indices.find((i) => i.piege === piege);
          const idIndice = `indice-${offre.id}-${piege}`;
          return (
            <div key={piege} className="flex flex-wrap items-baseline gap-x-2">
              <label className="flex items-baseline gap-2">
                <input
                  type="checkbox"
                  checked={marques.includes(piege)}
                  aria-describedby={indice ? idIndice : undefined}
                  onChange={(e) => onMarquer(piege, e.target.checked)}
                />
                {PIEGES[piege]}
              </label>
              {indice && (
                <span id={idIndice} className="text-xs text-muted-foreground">
                  candidate : « {indice.extrait} »
                </span>
              )}
            </div>
          );
        })}
      </fieldset>
      <details className="mt-2">
        <summary className="cursor-pointer text-muted-foreground">Texte de l'Offre</summary>
        <p className="mt-1 whitespace-pre-wrap">{offre.texte}</p>
      </details>
    </article>
  );
}
