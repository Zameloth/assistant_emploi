import { defineConfig } from "@playwright/test";

// Deux serveurs, lancés dans l'ordre (le second sert le build du premier) :
// - `vite preview` du build de production, sans API ni base de données : les e2e `*.spec.ts`
//   simulent l'API au niveau du navigateur ;
// - l'app web réelle (`serveur-reel.py` : Dépôt factice, SQLite migré), pour `*.reel.spec.ts`.
export default defineConfig({
  testDir: "./e2e",
  webServer: [
    {
      command: "npm run build && npx vite preview --host 127.0.0.1 --port 4173 --strictPort",
      url: "http://127.0.0.1:4173",
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      command: "uv run python e2e/serveur-reel.py .e2e-depot 4174",
      url: "http://127.0.0.1:4174/healthz",
      // L'état du Dépôt est consommé par le test : jamais de serveur réutilisé.
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  projects: [
    {
      name: "chromium",
      testIgnore: /\.reel\.spec\.ts$/,
      use: { browserName: "chromium", baseURL: "http://127.0.0.1:4173" },
    },
    {
      name: "reel",
      testMatch: /\.reel\.spec\.ts$/,
      // Un seul serveur, un seul Dépôt et une seule base pour tous les `*.reel.spec.ts` : en
      // parallèle, ils se marchent dessus (même Candidature, même pile).
      workers: 1,
      use: { browserName: "chromium", baseURL: "http://127.0.0.1:4174" },
    },
  ],
});
