# Frontend (PWA de suivi)

React, Vite, TypeScript, TanStack Router et Query, Tailwind, shadcn/ui, Motion (ADR 0002).
Servi en production par FastAPI, sur la même origine que l'API.

- `npm run dev` : serveur Vite ; l'API doit tourner sur `127.0.0.1:8000`.
- `npm test` : Vitest. `npm run test:e2e` : Playwright (fumée, sur le build ; `npx playwright install chromium` une fois).
- `npm run build` : build dans `dist/` (copié dans l'image par le stage Node du Dockerfile).

## Client TypeScript de l'API

`src/api/schema.d.ts` est généré depuis l'OpenAPI de FastAPI et commité. Après tout changement
d'endpoint ou de modèle Pydantic :

    npm run gen:api

La commande appelle `uv run python -m assistant_emploi.web.openapi` (sans serveur ni base de
données). La CI relance la génération et échoue si `schema.d.ts` diffère.

## Notes

- Le manifeste est statique (`public/manifest.webmanifest`). `vite-plugin-pwa` (service worker,
  Web Push) viendra avec l'issue dédiée.
- Les composants shadcn/ui sont ajoutés à la main au format shadcn (`components.json`, `src/components/ui`).
