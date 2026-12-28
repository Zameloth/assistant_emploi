/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    // Service worker limité au push et à la page de repli ; le manifeste reste statique (public/).
    VitePWA({
      strategies: "injectManifest",
      srcDir: "src",
      filename: "sw.ts",
      manifest: false,
      injectRegister: false,
      injectManifest: { globPatterns: ["offline.html"], rollupFormat: "iife" },
    }),
  ],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  // En dev, l'API reste servie par FastAPI (même origine en production, donc pas de CORS).
  server: {
    // `changeOrigin: false` : l'API compare `Origin` à l'hôte demandé (ADR 0003).
    proxy: Object.fromEntries(
      ["/api", "/healthz"].map((chemin) => [
        chemin,
        { target: "http://127.0.0.1:8000", changeOrigin: false },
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
