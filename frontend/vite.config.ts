/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  // En dev, l'API reste servie par FastAPI (même origine en production, donc pas de CORS).
  server: {
    proxy: Object.fromEntries(
      ["/healthz", "/offres", "/travaux"].map((chemin) => [
        chemin,
        {
          target: "http://127.0.0.1:8000",
          // Une navigation du navigateur (ex. /offres/123) reste à la SPA, pas à l'API.
          bypass: (req: { headers: { accept?: string } }) =>
            req.headers.accept?.includes("text/html") ? "/index.html" : undefined,
        },
      ]),
    ),
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
