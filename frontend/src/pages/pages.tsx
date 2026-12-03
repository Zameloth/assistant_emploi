import type { ReactNode } from "react";

export { PageAConfirmer, PageDetailAConfirmer } from "@/pages/a-confirmer";

function PageVide({ titre, children }: { titre: string; children?: ReactNode }) {
  return (
    <section className="p-6">
      <h1 className="text-2xl font-semibold">{titre}</h1>
      <p className="mt-2 text-muted-foreground">{children ?? "Rien à afficher pour l'instant."}</p>
    </section>
  );
}

export const PageTri = () => <PageVide titre="Tri" />;
export const PageCandidatures = () => <PageVide titre="Candidatures" />;
export const PageLabels = () => <PageVide titre="Labels" />;
export const PageOffre = ({ id }: { id: string }) => <PageVide titre={`Offre ${id}`} />;
