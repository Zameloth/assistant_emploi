import { useSyncExternalStore } from "react";

/** Suit une media query : la disposition téléphone/PC se décide en JS, donc se teste. */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (notifier) => {
      const liste = window.matchMedia(query);
      liste.addEventListener("change", notifier);
      return () => liste.removeEventListener("change", notifier);
    },
    () => window.matchMedia(query).matches,
  );
}
