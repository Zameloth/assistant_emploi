import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { LIBELLES_SUGGESTION, TYPES_ENTRETIEN, type TypeEntretien } from "@/lib/libelles-suivi";

type Suggestion = components["schemas"]["SuggestionAffichee"];

const STATUTS: Record<Suggestion["statut"], string> = {
  en_attente: "En attente",
  confirmee: "Confirmée",
  ecartee: "Écartée",
  caduque: "Caduque",
};

/** L'utilisateur relance lui-même (brouillon et envoi : #56) : on note qu'il l'a fait. */
const libelleConfirmer = (type: Suggestion["type"]) =>
  type === "relance" ? "Je l'ai relancé moi-même" : "Confirmer";

const PARIS = "Europe/Paris";
const JOUR = new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeZone: PARIS });

function partiesDeParis(instant: Date) {
  return Object.fromEntries(
    new Intl.DateTimeFormat("en-GB", {
      timeZone: PARIS,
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
}

/** « 2026-12-10T14:30 » (saisie à l'heure de Paris) avec son décalage, que l'API exige. */
export function avecDecalageDeParis(saisie: string): string {
  const instant = new Date(`${saisie}:00Z`);
  const p = partiesDeParis(instant);
  const heureDeParis = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute);
  const minutes = Math.round((heureDeParis - instant.getTime()) / 60000);
  const signe = minutes < 0 ? "-" : "+";
  const hh = String(Math.floor(Math.abs(minutes) / 60)).padStart(2, "0");
  const mm = String(Math.abs(minutes) % 60).padStart(2, "0");
  return `${saisie}:00${signe}${hh}:${mm}`;
}

/** L'instant ISO reçu de l'API, à l'heure de Paris, pour un champ `datetime-local`. */
export function saisieDeParis(iso: string): string {
  const p = partiesDeParis(new Date(iso));
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}

type Saisie = { date_entretien?: string; type_entretien?: TypeEntretien };
type Decision = ReturnType<typeof useDecision>;

function useDecision(id: number, onSuccess?: () => void) {
  const queryClient = useQueryClient();
  const [erreur, setErreur] = useState<string | null>(null);
  const decider = useMutation({
    mutationFn: async ({
      action,
      saisie,
    }: {
      action: "confirmer" | "ecarter";
      saisie?: Saisie;
    }) => {
      const params = { params: { path: { suggestion_id: id } } };
      const { error, response } =
        action === "confirmer"
          ? await api.POST("/api/suggestions/{suggestion_id}/confirmer", {
              ...params,
              body: saisie ?? {},
            })
          : await api.POST("/api/suggestions/{suggestion_id}/ecarter", params);
      if (!response.ok) {
        const detail = (error as { detail?: unknown } | undefined)?.detail;
        throw new Error(typeof detail === "string" ? detail : `Échec (${response.status})`);
      }
    },
    onMutate: () => setErreur(null),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["suggestions"] });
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

function Resume({ suggestion }: { suggestion: Suggestion }) {
  const { message } = suggestion;
  return (
    <>
      <span className="font-medium">{LIBELLES_SUGGESTION[suggestion.type]}</span>
      <span className="block text-sm text-muted-foreground">
        {suggestion.entreprise ?? suggestion.dossier}
        {suggestion.intitule ? ` · ${suggestion.intitule}` : ""}
      </span>
      {message && (
        <span className="block text-sm text-muted-foreground">
          « {message.objet} » · {message.expediteur} · {JOUR.format(new Date(message.recu_le))}
        </span>
      )}
    </>
  );
}

function Boutons({
  suggestion,
  decision: { decider, erreur },
  avecConfirmer,
}: {
  suggestion: Suggestion;
  decision: Decision;
  avecConfirmer: boolean;
}) {
  return (
    <>
      <div className="mt-2 flex gap-2">
        {avecConfirmer && (
          <button
            type="button"
            className={BOUTON_PRINCIPAL}
            disabled={decider.isPending}
            onClick={() => decider.mutate({ action: "confirmer" })}
          >
            {libelleConfirmer(suggestion.type)}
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
    </>
  );
}

function Ligne({ suggestion }: { suggestion: Suggestion }) {
  const decision = useDecision(suggestion.id);
  return (
    <li className="rounded-lg border border-border p-3">
      <Link to="/a-confirmer/$id" params={{ id: String(suggestion.id) }} className="block">
        <Resume suggestion={suggestion} />
      </Link>
      {/* Un Entretien se confirme depuis son détail, où l'on saisit sa date et son type. */}
      <Boutons
        suggestion={suggestion}
        decision={decision}
        avecConfirmer={!suggestion.saisie_entretien}
      />
    </li>
  );
}

/** L'Envoi de chaque Dossier « prête » : il ouvre la vue Envoi, comme la carte de la
 * Candidature. */
function AEnvoyer() {
  const candidatures = useQuery({
    queryKey: ["candidatures"],
    queryFn: async () => (await api.GET("/api/candidatures")).data ?? [],
  });
  const pretes = candidatures.data?.filter((c) => c.etat === "prete") ?? [];
  if (pretes.length === 0) return null;
  return (
    <section aria-label="À envoyer" className="mt-4">
      <h2 className="text-sm font-semibold">À envoyer</h2>
      <ul className="mt-2 flex flex-col gap-3">
        {pretes.map((c) => (
          <li key={c.dossier} className="rounded-lg border border-border p-3">
            <span className="font-medium">Envoi d'un Dossier prêt</span>
            <span className="block text-sm text-muted-foreground">
              {c.entreprise} · {c.intitule}
            </span>
            <Link
              to="/candidatures"
              search={{ dossier: c.dossier, vue: "envoi" }}
              aria-label={`Envoi ${c.entreprise}`}
              className={`${BOUTON_PRINCIPAL} mt-2 inline-block`}
            >
              Envoi
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function PageAConfirmer() {
  const suggestions = useQuery({
    queryKey: ["suggestions"],
    queryFn: async () => (await api.GET("/api/suggestions")).data ?? [],
  });
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">À confirmer</h1>
      <AEnvoyer />
      {suggestions.data?.length === 0 && (
        <p className="mt-2 text-muted-foreground">Rien à confirmer.</p>
      )}
      <ul className="mt-4 flex flex-col gap-3">
        {suggestions.data?.map((p) => (
          <Ligne key={p.id} suggestion={p} />
        ))}
      </ul>
      <EmailsSansSuite />
    </section>
  );
}

/** Les emails reçus et lus sans suggestion : liés à aucune Candidature, ou à une Candidature
 * close, ou sans rien à confirmer. Visibles, jamais une suggestion. */
function EmailsSansSuite() {
  const messages = useQuery({
    queryKey: ["messages-sans-suite"],
    queryFn: async () => (await api.GET("/api/messages/sans-suite")).data ?? [],
  });
  if (!messages.data?.length) return null;
  return (
    <section aria-label="Emails sans suite" className="mt-8">
      <h2 className="text-lg font-semibold">Emails sans suite</h2>
      <p className="text-sm text-muted-foreground">
        Reçus, mais sans rien à confirmer : aucune Candidature, une Candidature close ou un message
        sans transition.
      </p>
      <ul className="mt-2 flex flex-col gap-2">
        {messages.data.map((m) => (
          <li key={m.id} className="rounded-lg border border-border p-3 text-sm">
            <span className="font-medium">{m.objet}</span>
            <span className="block text-muted-foreground">
              {m.expediteur} · {JOUR.format(new Date(m.recu_le))}
            </span>
            <span className="block text-muted-foreground">
              {m.entreprise ? `Candidature ${m.entreprise}` : "Aucune Candidature rattachée"}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function FormulaireEntretien({
  suggestion,
  onConfirmer,
  desactive,
}: {
  suggestion: Suggestion;
  onConfirmer: (saisie: Saisie) => void;
  desactive: boolean;
}) {
  const [date, setDate] = useState(
    suggestion.date_entretien ? saisieDeParis(suggestion.date_entretien) : "",
  );
  const [type, setType] = useState<TypeEntretien | "">(suggestion.type_entretien ?? "");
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
  const suggestion = useQuery({
    queryKey: ["suggestions", id],
    queryFn: async () =>
      (
        await api.GET("/api/suggestions/{suggestion_id}", {
          params: { path: { suggestion_id: Number(id) } },
        })
      ).data ?? null,
  });
  const decision = useDecision(Number(id), () => void navigate({ to: "/a-confirmer" }));
  const p = suggestion.data;
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">À confirmer n° {id}</h1>
      {p && (
        <>
          <p className="mt-2">
            <Resume suggestion={p} />
          </p>
          {p.statut !== "en_attente" ? (
            <p className="mt-4 text-sm font-medium">{STATUTS[p.statut]}</p>
          ) : p.saisie_entretien ? (
            <>
              <FormulaireEntretien
                suggestion={p}
                desactive={decision.decider.isPending}
                onConfirmer={(saisie) => decision.decider.mutate({ action: "confirmer", saisie })}
              />
              <Boutons suggestion={p} decision={decision} avecConfirmer={false} />
            </>
          ) : (
            <Boutons suggestion={p} decision={decision} avecConfirmer />
          )}
        </>
      )}
    </section>
  );
}
