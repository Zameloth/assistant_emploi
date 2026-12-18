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

/** Aucune couleur, aucun repère de Verdict sous `racine` : ni classe, ni style inline, ni attribut. */
export function expectSansCouleur(racine: Element) {
  for (const el of [racine, ...racine.querySelectorAll("*")]) {
    expect(el.getAttribute("class") ?? "").not.toMatch(/verdict|appreciation/);
    expect(el.getAttribute("style") ?? "").not.toMatch(/color|background|oklch|rgb|hsl/);
    expect(el.getAttribute("aria-label") ?? "").not.toMatch(/^Verdict/);
    expect(el.getAttributeNames().filter((n) => /verdict|couleur|color/i.test(n))).toEqual([]);
  }
}
