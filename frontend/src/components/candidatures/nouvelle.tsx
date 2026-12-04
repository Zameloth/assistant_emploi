import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";

const CHAMP = "rounded-md border border-border p-2";
const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";

type Saisie = Record<"url" | "texte" | "entreprise" | "titre" | "ville", string>;
const VIDE: Saisie = { url: "", texte: "", entreprise: "", titre: "", ville: "" };

/** Le message d'une réponse d'erreur : le `detail` texte, ou la validation de l'API. */
function messageDe(erreur: unknown, statut: number): string {
  const detail = (erreur as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return "Colle l'URL ou le texte de l'annonce.";
  return `Échec (${statut})`;
}

/**
 * La création à la main : `POST /api/candidatures` avec l'URL ou le texte collé. Si l'API ne
 * peut pas déduire l'Offre (422), elle nomme ce qui manque et on le saisit ici.
 */
export function NouvelleCandidature({ onFerme }: { onFerme: () => void }) {
  const queryClient = useQueryClient();
  const [saisie, setSaisie] = useState<Saisie>(VIDE);
  const [erreur, setErreur] = useState<string | null>(null);
  const [champsManquants, setChampsManquants] = useState(false);
  const champ = (cle: keyof Saisie) => ({
    value: saisie[cle],
    onChange: (e: { target: { value: string } }) => setSaisie({ ...saisie, [cle]: e.target.value }),
  });
  const creer = useMutation({
    mutationFn: async () => {
      // Les champs vides ne sont pas envoyés : l'API les déduit, ou les réclame.
      // Le schéma généré les croit obligatoires (valeurs par défaut côté API) : d'où le cast.
      const corps = Object.fromEntries(
        Object.entries(saisie).filter(([, v]) => v.trim() !== ""),
      ) as unknown as components["schemas"]["DemandeCandidature"];
      const { error, response } = await api.POST("/api/candidatures", { body: corps });
      if (!response.ok) {
        if (response.status === 422) setChampsManquants(true);
        throw new Error(messageDe(error, response.status));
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
        URL de l'annonce
        <input type="url" className={CHAMP} {...champ("url")} />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Texte de l'annonce
        <textarea rows={4} className={CHAMP} {...champ("texte")} />
      </label>
      {champsManquants && (
        <>
          <label className="flex flex-col gap-1 text-sm">
            Entreprise
            <input className={CHAMP} {...champ("entreprise")} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            Titre
            <input className={CHAMP} {...champ("titre")} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            Ville
            <input className={CHAMP} {...champ("ville")} />
          </label>
        </>
      )}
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
