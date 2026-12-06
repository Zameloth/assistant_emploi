import type { ComponentProps } from "react";
import { cn } from "@/lib/utils";

/** Une vue ouverte sur une Candidature (panneau, Relecture, formulaire, Envoi) : latérale et
 * collée en haut sur PC, plein écran sur téléphone. `pleinEcran` la garde plein écran sur PC
 * aussi (Relecture). */
export function VueLaterale({
  surPc,
  pleinEcran = false,
  largeur = "w-[28rem]",
  className,
  ...props
}: ComponentProps<"aside"> & { surPc: boolean; pleinEcran?: boolean; largeur?: string }) {
  return (
    <aside
      {...props}
      className={cn(
        "overflow-y-auto bg-background p-4",
        surPc && !pleinEcran
          ? `sticky top-0 h-dvh ${largeur} shrink-0 self-start border-l border-border`
          : "fixed inset-0 z-50",
        className,
      )}
    />
  );
}
