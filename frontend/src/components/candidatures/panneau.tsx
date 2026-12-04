import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { X } from "lucide-react";
import { api } from "@/api/client";
import { cn } from "@/lib/utils";
import { type Detail, LIBELLES_ACTION, LIBELLES_ETAT, LIBELLES_EVENEMENT } from "./libelles";

const JOUR = new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeZone: "Europe/Paris" });

function Evenement({ evenement }: { evenement: Detail["journal"][number] }) {
  const type = LIBELLES_EVENEMENT[evenement.type];
  const vers = evenement.vers ? ` → ${LIBELLES_ETAT[evenement.vers]}` : "";
  return (
    <li className="border-l-2 border-border pl-3">
      <span className="font-medium">{type + vers}</span>
      <span className="ml-2 text-sm text-muted-foreground">
        {JOUR.format(new Date(evenement.date))}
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
      {c && c.actions_en_attente.length > 0 && (
        <section aria-label="Actions en attente" className="mt-4">
          <h3 className="text-sm font-semibold">En attente de confirmation</h3>
          <ul className="mt-1 flex flex-col gap-1">
            {c.actions_en_attente.map((a) => (
              <li key={a.id}>
                <Link
                  to="/a-confirmer/$id"
                  params={{ id: String(a.id) }}
                  className="text-sm text-primary underline"
                >
                  {LIBELLES_ACTION[a.type]}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section aria-label="Journal" className="mt-4">
        <h3 className="text-sm font-semibold">Journal</h3>
        <ol className="mt-1 flex flex-col gap-2">
          {c?.journal.map((e, i) => <Evenement key={i} evenement={e} />)}
        </ol>
      </section>
      {/* Emplacement du Dossier de candidature (CV, lettre) : #58. */}
      <section aria-label="Dossier" data-emplacement="dossier" className="mt-4" />
    </aside>
  );
}
