import { Link } from "@tanstack/react-router";
import { Briefcase, CircleCheck, Layers, Settings, Tags } from "lucide-react";
import { cn } from "@/lib/utils";

const ONGLETS = [
  { to: "/tri", nom: "Tri", Icone: Layers },
  { to: "/candidatures", nom: "Candidatures", Icone: Briefcase },
  { to: "/a-confirmer", nom: "À confirmer", Icone: CircleCheck },
  { to: "/labels", nom: "Labels", Icone: Tags },
  { to: "/reglages", nom: "Réglages", Icone: Settings },
] as const;

/** Largeur à partir de laquelle la barre passe sur le côté (breakpoint `md` de Tailwind). */
export const QUERY_PC = "(min-width: 768px)";

export function Onglets({ surPc }: { surPc: boolean }) {
  return (
    <nav
      aria-label="Onglets"
      data-disposition={surPc ? "cote" : "bas"}
      className={cn(
        "flex border-border bg-background",
        surPc
          ? "h-dvh w-56 shrink-0 flex-col gap-1 border-r p-3"
          : "fixed inset-x-0 bottom-0 justify-around border-t pb-[env(safe-area-inset-bottom)]",
      )}
    >
      {ONGLETS.map(({ to, nom, Icone }) => (
        <Link
          key={to}
          to={to}
          className={cn(
            "flex items-center gap-2 rounded-md focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary text-sm text-muted-foreground transition-colors hover:bg-muted",
            "aria-[current=page]:font-semibold aria-[current=page]:text-primary",
            surPc ? "px-3 py-2" : "flex-1 flex-col gap-1 py-2 text-xs",
          )}
        >
          <Icone className="size-5" aria-hidden />
          {nom}
        </Link>
      ))}
    </nav>
  );
}
