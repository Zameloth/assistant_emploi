import { defineConfig } from "@playwright/test";

// Fumée sur le build de production servi par `vite preview` (sans API ni base de données).
export default defineConfig({
  testDir: "./e2e",
  webServer: {
    command: "npm run build && npx vite preview --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173",
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
  use: { baseURL: "http://127.0.0.1:4173" },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
