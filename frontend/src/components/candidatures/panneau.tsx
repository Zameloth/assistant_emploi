import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { X } from "lucide-react";
import { api } from "@/api/client";
import { cn } from "@/lib/utils";
import { LIBELLES_SUGGESTION, TYPES_ENTRETIEN } from "@/lib/libelles-suivi";
import { type Evenement, LIBELLES_ETAT, LIBELLES_EVENEMENT } from "./libelles";

const FUSEAU = "Europe/Paris";
const JOUR = new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeZone: FUSEAU });
const JOUR_ET_HEURE = new Intl.DateTimeFormat("fr-FR", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: FUSEAU,
});

/** Un instant (avec heure) se lit à l'heure de Paris ; un simple jour reste un jour. */
function dater(date: string): string {
  return date.includes("T") ? JOUR_ET_HEURE.format(new Date(date)) : JOUR.format(new Date(date));
}

function LigneDuJournal({ evenement }: { evenement: Evenement }) {
  const type = LIBELLES_EVENEMENT[evenement.type];
  const vers = evenement.vers ? ` → ${LIBELLES_ETAT[evenement.vers]}` : "";
  const entretien = TYPES_ENTRETIEN.find(([t]) => t === evenement.type_entretien)?.[1];
  return (
    <li className="border-l-2 border-border pl-3">
      <span className="font-medium">{type + vers + (entretien ? ` (${entretien})` : "")}</span>
      <span className="ml-2 text-sm text-muted-foreground">
        {dater(evenement.date)}
      </span>
      {evenement.note && <span className="block text-sm">{evenement.note}</span>}
    </li>
  );
}

/** Le panneau d'une Candidature : latéral sur PC, plein écran sur téléphone. */
export function Panneau({ dossier, surPc }: { dossier: string; surPc: boolean }) {
  const detail = useQuery({
    queryKey: ["candidatures", dossier],
    queryFn: async () =>
      (
        await api.GET("/api/candidatures/{dossier}", {
          params: { path: { dossier } },
        })
      ).data ?? null,
  });
  const c = detail.data;
  return (
    <aside
      aria-label={c ? `Candidature ${c.entreprise}` : "Candidature"}
      data-panneau
      className={cn(
        "overflow-y-auto bg-background p-4",
        surPc ? "sticky top-0 h-dvh w-96 shrink-0 self-start border-l border-border" : "fixed inset-0 z-50",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">{c?.entreprise ?? dossier}</h2>
          {c && (
            <p className="text-sm text-muted-foreground">
              {c.intitule} · {LIBELLES_ETAT[c.etat]}
            </p>
          )}
        </div>
        <Link
          to="/candidatures"
          search={{}}
          aria-label="Fermer"
          className="rounded-md p-1 hover:bg-muted"
        >
          <X className="size-5" aria-hidden />
        </Link>
      </div>
      {c && c.suggestions_en_attente.length > 0 && (
        <section aria-label="Suggestions en attente" className="mt-4">
          <h3 className="text-sm font-semibold">En attente de confirmation</h3>
          <ul className="mt-1 flex flex-col gap-1">
            {c.suggestions_en_attente.map((a) => (
              <li key={a.id}>
                <Link
                  to="/a-confirmer/$id"
                  params={{ id: String(a.id) }}
                  className="text-sm text-primary underline"
                >
                  {LIBELLES_SUGGESTION[a.type]}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-label="Journal" className="mt-4">
        <h3 className="text-sm font-semibold">Journal</h3>
        <ol className="mt-1 flex flex-col gap-2">
          {c?.journal.map((e, i) => <LigneDuJournal key={i} evenement={e} />)}
        </ol>
      </section>
      {c?.ouvert && (
        <section aria-label="Dossier" className="mt-4">
          <h3 className="text-sm font-semibold">Dossier de candidature</h3>
          <div className="mt-1 flex flex-col gap-1">
            {c.etat === "en_preparation" && (
              <Link
                to="/candidatures"
                search={{ dossier, vue: "relecture" }}
                className="text-sm text-primary underline"
              >
                {c.a_relire ? "Relire le Dossier" : "Voir le Dossier"}
              </Link>
            )}
            {c.etat === "prete" && (
              <Link
                to="/candidatures"
                search={{ dossier, vue: "envoi" }}
                className="text-sm text-primary underline"
              >
                Envoyer le Dossier
              </Link>
            )}
            <Link
              to="/candidatures"
              search={{ dossier, vue: "formulaire" }}
              className="text-sm text-primary underline"
            >
              Remplir le formulaire
            </Link>
          </div>
        </section>
      )}
    </aside>
  );
}
