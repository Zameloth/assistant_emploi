import type { ReactNode } from "react";

export { PageAConfirmer, PageDetailAConfirmer } from "@/pages/a-confirmer";
export { PageOffre } from "@/pages/offre";
export { PageTri } from "@/pages/tri";

function PageVide({ titre, children }: { titre: string; children?: ReactNode }) {
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">{titre}</h1>
      <p className="mt-2 text-muted-foreground">{children ?? "Rien à afficher pour l'instant."}</p>
    </section>
  );
}

export const PageCandidatures = () => <PageVide titre="Candidatures" />;
export const PageLabels = () => <PageVide titre="Labels" />;
