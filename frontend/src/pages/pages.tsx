import type { ReactNode } from "react";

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
export const PageAConfirmer = () => <PageVide titre="À confirmer" />;
export const PageLabels = () => <PageVide titre="Labels" />;
export const PageDetailAConfirmer = ({ id }: { id: string }) => (
  <PageVide titre={`À confirmer n° ${id}`} />
);
export const PageOffre = ({ id }: { id: string }) => <PageVide titre={`Offre ${id}`} />;
