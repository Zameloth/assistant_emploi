import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { render, waitFor } from "@testing-library/react";
import { vi } from "vitest";
import { App } from "@/app";
import { createAppRouter } from "@/router";

/** Simule la largeur de l'écran : `matchMedia("(min-width: Npx)")` répond selon `largeur`. */
export function fixerLargeur(largeur: number) {
  vi.stubGlobal("matchMedia", (query: string) => {
    const min = Number(/min-width:\s*(\d+)px/.exec(query)?.[1] ?? 0);
    return {
      matches: largeur >= min,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    };
  });
}

export async function afficher(chemin: string, largeur = 390) {
  fixerLargeur(largeur);
  const router = createAppRouter(createMemoryHistory({ initialEntries: [chemin] }));
  const rendu = render(<App router={router} queryClient={new QueryClient()} />);
  await router.load();
  // La coquille fond depuis `opacity: 0` (`motion.main`, 180 ms) : tant qu'elle n'a pas fini,
  // `toBeVisible` échoue au gré de la charge de la machine (#102). On attend l'état stable.
  await waitFor(() => expect(rendu.container.querySelector("main")).toBeVisible());
  return { router, ...rendu };
}
