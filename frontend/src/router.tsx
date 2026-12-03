import type { QueryClient } from "@tanstack/react-query";
import {
  createRootRouteWithContext,
  createRoute,
  createRouter,
  Outlet,
  redirect,
  type RouterHistory,
  useRouterState,
} from "@tanstack/react-router";
import { MotionConfig, motion } from "motion/react";
import { Onglets } from "@/components/onglets";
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
  return (
    <MotionConfig reducedMotion="user">
      <div className="flex min-h-dvh flex-col-reverse md:flex-row">
        <Onglets />
        <motion.main
          key={chemin}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.18 }}
          className="min-w-0 flex-1 pb-20 md:pb-0"
        >
          <Outlet />
        </motion.main>
      </div>
    </MotionConfig>
  );
}

const racine = createRootRouteWithContext<{ queryClient: QueryClient }>()({ component: Coquille });

const accueil = createRoute({
  getParentRoute: () => racine,
  path: "/",
  beforeLoad: () => {
    throw redirect({ to: "/tri", replace: true });
  },
});
const tri = createRoute({ getParentRoute: () => racine, path: "/tri", component: PageTri });
const candidatures = createRoute({
  getParentRoute: () => racine,
  path: "/candidatures",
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
const labels = createRoute({ getParentRoute: () => racine, path: "/labels", component: PageLabels });
const offre = createRoute({
  getParentRoute: () => racine,
  path: "/offres/$id",
  component: function Offre() {
    return <PageOffre id={offre.useParams().id} />;
  },
});

const arbre = racine.addChildren([accueil, tri, candidatures, aConfirmer, detailAConfirmer, labels, offre]);

export function createAppRouter(history: RouterHistory, queryClient: QueryClient) {
  return createRouter({ routeTree: arbre, history, context: { queryClient } });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
