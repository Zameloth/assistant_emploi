import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";

const CHAMP = "rounded-md border border-border p-2";
const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";

type Champ = "entreprise" | "titre" | "ville";
type Saisie = Record<"url" | "texte" | Champ, string>;
const VIDE: Saisie = { url: "", texte: "", entreprise: "", titre: "", ville: "" };
const CHAMPS: readonly (readonly [Champ, string])[] = [
  ["entreprise", "Entreprise"],
  ["titre", "Titre"],
  ["ville", "Ville"],
];

type Refus = { message: string; champs: readonly Champ[] };

const estUnChamp = (nom: unknown): nom is Champ => CHAMPS.some(([c]) => c === nom);

/**
 * Le refus de l'API (422, ou 502 quand la page est inaccessible) : `detail` est un objet
 * `{ message, champs_manquants }`, une chaîne (repli : on propose tous les champs) ou la liste
 * d'une validation Pydantic (on demande l'URL ou le texte).
 */
function refusDe(erreur: unknown, statut: number): Refus {
  const detail = (erreur as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return { message: detail, champs: CHAMPS.map(([c]) => c) };
  if (Array.isArray(detail)) {
    return { message: "Colle l'URL ou le texte de l'Offre.", champs: [] };
  }
  if (detail && typeof detail === "object") {
    const { message, champs_manquants } = detail as {
      message?: string;
      champs_manquants?: unknown;
    };
    return {
      message: message ?? `Échec (${statut})`,
      champs: Array.isArray(champs_manquants) ? champs_manquants.filter(estUnChamp) : [],
    };
  }
  return { message: `Échec (${statut})`, champs: [] };
}

/**
 * La création à la main : `POST /api/candidatures` avec l'URL ou le texte collé. Si l'API ne
 * peut pas déduire l'Offre (422), elle nomme ce qui manque et on le saisit ici.
 */
export function NouvelleCandidature({ onFerme }: { onFerme: () => void }) {
  const queryClient = useQueryClient();
  const [saisie, setSaisie] = useState<Saisie>(VIDE);
  const [erreur, setErreur] = useState<string | null>(null);
  const [champsManquants, setChampsManquants] = useState<readonly Champ[]>([]);
  const champ = (cle: keyof Saisie) => ({
    value: saisie[cle],
    onChange: (e: { target: { value: string } }) => setSaisie({ ...saisie, [cle]: e.target.value }),
  });
  const creer = useMutation({
    mutationFn: async () => {
      const { url, texte, entreprise, titre, ville } = saisie;
      // L'URL et le texte vides ne sont pas envoyés ; l'API déduit le reste ou le réclame.
      const body = {
        ...(url.trim() && { url: url.trim() }),
        ...(texte.trim() && { texte: texte.trim() }),
        entreprise: entreprise.trim(),
        titre: titre.trim(),
        ville: ville.trim(),
      };
      const { error, response } = await api.POST("/api/candidatures", { body });
      if (!response.ok) {
        const refus = refusDe(error, response.status);
        if ([422, 502, 503].includes(response.status)) setChampsManquants(refus.champs);
        throw new Error(refus.message);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["candidatures"] });
      onFerme();
    },
    onError: (e: Error) => setErreur(e.message),
  });
  const soumettre = (e: FormEvent) => {
    e.preventDefault();
    creer.mutate();
  };
  return (
    <form
      onSubmit={soumettre}
      aria-label="Nouvelle Candidature"
      className="mt-4 flex max-w-xl flex-col gap-3 rounded-lg border border-border p-4"
    >
      <label className="flex flex-col gap-1 text-sm">
        URL de l'Offre
        <input type="url" className={CHAMP} {...champ("url")} />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Texte de l'Offre
        <textarea rows={4} className={CHAMP} {...champ("texte")} />
      </label>
      {CHAMPS.filter(([c]) => champsManquants.includes(c)).map(([c, nom]) => (
        <label key={c} className="flex flex-col gap-1 text-sm">
          {nom}
          <input className={CHAMP} {...champ(c)} />
        </label>
      ))}
      {erreur && (
        <p role="alert" className="text-sm text-destructive">
          {erreur}
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={creer.isPending}
          className={`${BOUTON} bg-primary text-primary-foreground hover:bg-primary/90`}
        >
          Créer
        </button>
        <button type="button" className={BOUTON} onClick={onFerme}>
          Annuler
        </button>
      </div>
    </form>
  );
}
