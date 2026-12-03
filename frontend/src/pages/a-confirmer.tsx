import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";

type Proposition = components["schemas"]["PropositionAffichee"];

const LIBELLES: Record<string, string> = {
  relance: "Relance",
  sans_reponse: "Passer à « sans réponse »",
  abandon: "Abandonner la Candidature",
  entretien: "Entretien",
};

const TYPES_ENTRETIEN = [
  ["rh", "RH"],
  ["technique", "Technique"],
  ["cas_pratique", "Cas pratique"],
  ["manager", "Manager"],
  ["autre", "Autre"],
] as const;
type TypeEntretien = (typeof TYPES_ENTRETIEN)[number][0];

const libelle = (type: string) => LIBELLES[type] ?? type;

/** « 2026-12-10T14:30 » (saisie à l'heure de Paris) avec son décalage, que l'API exige. */
export function avecDecalageDeParis(saisie: string): string {
  const instant = new Date(`${saisie}:00Z`);
  const parties = Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: "Europe/Paris",
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    })
      .formatToParts(instant)
      .map((p) => [p.type, p.value]),
  );
  const heureDeParis = Date.UTC(
    Number(parties.year),
    Number(parties.month) - 1,
    Number(parties.day),
    Number(parties.hour),
    Number(parties.minute),
  );
  const minutes = Math.round((heureDeParis - instant.getTime()) / 60000);
  const signe = minutes < 0 ? "-" : "+";
  const abs = Math.abs(minutes);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  return `${saisie}:00${signe}${hh}:${mm}`;
}

type Saisie = { date_entretien?: string; type_entretien?: TypeEntretien };

function useDecision(id: number, onSuccess?: () => void) {
  const queryClient = useQueryClient();
  const [erreur, setErreur] = useState<string | null>(null);
  const decider = useMutation({
    mutationFn: async ({ action, saisie }: { action: "confirmer" | "ecarter"; saisie?: Saisie }) => {
      const params = { params: { path: { proposition_id: id } } };
      const { error, response } =
        action === "confirmer"
          ? await api.POST("/api/propositions/{proposition_id}/confirmer", {
              ...params,
              body: saisie ?? {},
            })
          : await api.POST("/api/propositions/{proposition_id}/ecarter", params);
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["propositions"] });
      onSuccess?.();
    },
    onError: (e: Error) => setErreur(e.message),
  });
  return { decider, erreur };
}

function Alerte({ message }: { message: string | null }) {
  return message ? (
    <p role="alert" className="mt-2 text-sm text-destructive">
      {message}
    </p>
  ) : null;
}

const BOUTON =
  "rounded-md border border-border px-3 py-1.5 text-sm hover:bg-muted disabled:opacity-50";
const BOUTON_PRINCIPAL = `${BOUTON} bg-primary text-primary-foreground hover:bg-primary/90`;

function Ligne({ proposition }: { proposition: Proposition }) {
  const { decider, erreur } = useDecision(proposition.id);
  const sansSaisie = proposition.type !== "entretien";
  return (
    <li className="rounded-lg border border-border p-3">
      <Link to="/a-confirmer/$id" params={{ id: String(proposition.id) }} className="block">
        <span className="font-medium">{libelle(proposition.type)}</span>
        <span className="block text-sm text-muted-foreground">
          {proposition.entreprise ?? proposition.dossier}
          {proposition.intitule ? ` · ${proposition.intitule}` : ""}
        </span>
      </Link>
      <div className="mt-2 flex gap-2">
        {sansSaisie && (
          <button
            type="button"
            className={BOUTON_PRINCIPAL}
            disabled={decider.isPending}
            onClick={() => decider.mutate({ action: "confirmer" })}
          >
            Confirmer
          </button>
        )}
        <button
          type="button"
          className={BOUTON}
          disabled={decider.isPending}
          onClick={() => decider.mutate({ action: "ecarter" })}
        >
          Écarter
        </button>
      </div>
      <Alerte message={erreur} />
    </li>
  );
}

export function PageAConfirmer() {
  const propositions = useQuery({
    queryKey: ["propositions"],
    queryFn: async () => (await api.GET("/api/propositions")).data ?? [],
  });
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">À confirmer</h1>
      {propositions.data?.length === 0 && (
        <p className="mt-2 text-muted-foreground">Rien à confirmer.</p>
      )}
      <ul className="mt-4 flex flex-col gap-3">
        {propositions.data?.map((p) => <Ligne key={p.id} proposition={p} />)}
      </ul>
    </section>
  );
}

function FormulaireEntretien({
  proposition,
  onConfirmer,
  desactive,
}: {
  proposition: Proposition;
  onConfirmer: (saisie: Saisie) => void;
  desactive: boolean;
}) {
  const [date, setDate] = useState(proposition.date_entretien?.slice(0, 16) ?? "");
  const [type, setType] = useState<TypeEntretien | "">(
    (proposition.type_entretien as TypeEntretien | null) ?? "",
  );
  const soumettre = (e: FormEvent) => {
    e.preventDefault();
    if (date && type) {
      onConfirmer({ date_entretien: avecDecalageDeParis(date), type_entretien: type });
    }
  };
  return (
    <form onSubmit={soumettre} className="mt-4 flex flex-col gap-3">
      <label className="flex flex-col gap-1 text-sm">
        Date et heure
        <input
          type="datetime-local"
          value={date}
          onChange={(e) => setDate(e.target.value)}
          className="rounded-md border border-border p-2"
        />
      </label>
      <label className="flex flex-col gap-1 text-sm">
        Type d'Entretien
        <select
          value={type}
          onChange={(e) => setType(e.target.value as TypeEntretien | "")}
          className="rounded-md border border-border p-2"
        >
          <option value="">Choisir…</option>
          {TYPES_ENTRETIEN.map(([valeur, nom]) => (
            <option key={valeur} value={valeur}>
              {nom}
            </option>
          ))}
        </select>
      </label>
      <button type="submit" className={BOUTON_PRINCIPAL} disabled={desactive || !date || !type}>
        Confirmer
      </button>
    </form>
  );
}

export function PageDetailAConfirmer({ id }: { id: string }) {
  const navigate = useNavigate();
  const proposition = useQuery({
    queryKey: ["propositions", id],
    queryFn: async () =>
      (await api.GET("/api/propositions/{proposition_id}", { params: { path: { proposition_id: Number(id) } } }))
        .data ?? null,
  });
  const { decider, erreur } = useDecision(Number(id), () => void navigate({ to: "/a-confirmer" }));
  const p = proposition.data;
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">À confirmer n° {id}</h1>
      {p && (
        <>
          <p className="mt-2">{libelle(p.type)}</p>
          <p className="text-sm text-muted-foreground">
            {p.entreprise ?? p.dossier}
            {p.intitule ? ` · ${p.intitule}` : ""}
          </p>
          {p.type === "entretien" ? (
            <FormulaireEntretien
              proposition={p}
              desactive={decider.isPending}
              onConfirmer={(saisie) => decider.mutate({ action: "confirmer", saisie })}
            />
          ) : (
            <button
              type="button"
              className={`${BOUTON_PRINCIPAL} mt-4`}
              disabled={decider.isPending}
              onClick={() => decider.mutate({ action: "confirmer" })}
            >
              Confirmer
            </button>
          )}
          <button
            type="button"
            className={`${BOUTON} mt-4 ml-2`}
            disabled={decider.isPending}
            onClick={() => decider.mutate({ action: "ecarter" })}
          >
            Écarter
          </button>
          <Alerte message={erreur} />
        </>
      )}
    </section>
  );
}
