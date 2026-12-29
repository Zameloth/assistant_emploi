import {
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  redirect,
  type RouterHistory,
  useRouterState,
} from "@tanstack/react-router";
import { MotionConfig, motion } from "motion/react";
import { cn } from "@/lib/utils";
import { OffreDeLOnglet } from "@/components/offre-de-l-onglet";
import { Onglets, QUERY_PC } from "@/components/onglets";
import { useMediaQuery } from "@/hooks/use-media-query";
import { AvecPont } from "@/lib/pont";
import { PageReglages } from "@/pages/reglages";
import {
  PageAConfirmer,
  PageCandidatures,
  PageDetailAConfirmer,
  PageLabels,
  PageOffre,
  PageTri,
} from "@/pages/pages";

function Coquille() {
  const chemin = useRouterState({ select: (etat) => etat.location.pathname });
  // Une seule décision (largeur >= 768 px) pour la barre et la coquille : pas de `md:` en CSS.
  const surPc = useMediaQuery(QUERY_PC);
  return (
    <MotionConfig reducedMotion="user">
      <div
        data-coquille
        data-disposition={surPc ? "cote" : "bas"}
        className={cn("flex min-h-dvh", surPc ? "flex-row" : "flex-col-reverse")}
      >
        <Onglets surPc={surPc} />
        <motion.main
          key={chemin}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.18 }}
          className={cn("min-w-0 flex-1", !surPc && "pb-20")}
        >
          <Outlet />
        </motion.main>
      </div>
    </MotionConfig>
  );
}

const VUES_CANDIDATURE = ["relecture", "formulaire", "envoi"] as const;
type VueCandidature = (typeof VUES_CANDIDATURE)[number];

const racine = createRootRoute({
  component: () => (
    <AvecPont>
      <OffreDeLOnglet />
      <Coquille />
    </AvecPont>
  ),
});

const accueil = createRoute({
  getParentRoute: () => racine,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/tri", replace: true });
  },
});
const tri = createRoute({
  getParentRoute: () => racine,
  path: "/tri",
  // `file=a_lire` : la file « À lire » de la pile (#149).
  validateSearch: (search: Record<string, unknown>): { file?: "a_lire" } =>
    search.file === "a_lire" ? { file: "a_lire" } : {},
  component: function Tri() {
    return <PageTri vue={tri.useSearch().file ?? "pile"} />;
  },
});
const candidatures = createRoute({
  getParentRoute: () => racine,
  path: "/candidatures",
  // `vue=relecture` : le panneau de la Candidature s'élargit en écran de Relecture du Dossier ;
  // `vue=formulaire` : ce qu'il faut pour remplir le formulaire de l'Offre (#62) ;
  // `vue=envoi` : la vue Envoi d'un Dossier « prête » (#63).
  validateSearch: (search: Record<string, unknown>): { dossier?: string; vue?: VueCandidature } =>
    typeof search.dossier === "string"
      ? {
          dossier: search.dossier,
          ...(VUES_CANDIDATURE.includes(search.vue as VueCandidature)
            ? { vue: search.vue as VueCandidature }
            : {}),
        }
      : {},
  component: PageCandidatures,
});
const aConfirmer = createRoute({
  getParentRoute: () => racine,
  path: "/a-confirmer",
  component: PageAConfirmer,
});
const detailAConfirmer = createRoute({
  getParentRoute: () => racine,
  path: "/a-confirmer/$id",
  component: function DetailAConfirmer() {
    return <PageDetailAConfirmer id={detailAConfirmer.useParams().id} />;
  },
});
const labels = createRoute({
  getParentRoute: () => racine,
  path: "/labels",
  component: PageLabels,
});
const reglages = createRoute({
  getParentRoute: () => racine,
  path: "/reglages",
  component: PageReglages,
});
const offre = createRoute({
  getParentRoute: () => racine,
  path: "/offres/$id",
  component: function Offre() {
    return <PageOffre id={offre.useParams().id} />;
  },
});

const arbre = racine.addChildren([
  accueil,
  tri,
  candidatures,
  aConfirmer,
  detailAConfirmer,
  labels,
  offre,
  reglages,
]);

export function createAppRouter(history: RouterHistory) {
  return createRouter({ routeTree: arbre, history });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
