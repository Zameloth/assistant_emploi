import { QueryClient } from "@tanstack/react-query";
import { createMemoryHistory } from "@tanstack/react-router";
import { render } from "@testing-library/react";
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
  return { router, ...rendu };
}
