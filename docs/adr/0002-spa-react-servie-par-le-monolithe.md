# L'app de suivi est une SPA React servie par le monolithe FastAPI

L'app de suivi est une PWA unique (téléphone et PC) dont l'utilisateur est le seul utilisateur. Elle n'a pas d'état client complexe, si bien qu'un rendu serveur avec htmx aurait suffi. Nous choisissons pourtant une **SPA React + Vite + TypeScript**, parce que l'app doit être agréable et vivante au quotidien : un swipe sur la pile de tri, des cartes qui s'envolent, des transitions entre onglets. Ce poli coûte cher à obtenir avec htmx. L'argument showcase n'a pas pesé : la vitrine du projet, c'est l'agent et l'évaluation. Le front n'est pas un second déploiement. Le build Vite est produit dans un stage Node du Dockerfile et servi par **FastAPI** dans le container web, sur la même origine (une URL `tailscale serve`, pas de CORS, service worker à la racine). Le code vit dans `frontend/` du même dépôt.

L'API applicative vit sous `/api` ; `/healthz` et `/metrics` restent à la racine, et tout autre GET ou HEAD revient à la SPA (repli sur `index.html`), si bien qu'une route d'API ne peut jamais masquer une route de la SPA au rechargement.

## Considered Options

- **Rendu serveur (Jinja + htmx)** : un seul langage, sans toolchain Node. Rejeté, parce que le swipe et les animations y deviennent du JS fait main sans structure, alors que ce sont eux qui rendent l'app agréable.
- **SPA dans un container ou un projet séparé** : rejeté, parce qu'il ajoute du CORS, une seconde URL sur le tailnet et un second déploiement dans le Catalogue, pour rien.
- **Next.js ou SvelteKit côté serveur** : rejeté, parce que FastAPI est déjà le serveur et qu'un build statique suffit.

## Consequences

- Les modèles Pydantic restent la seule définition des données. Le front consomme un client TypeScript généré depuis l'OpenAPI de FastAPI (`openapi-typescript` + `openapi-fetch`), et la CI échoue s'il n'est plus à jour.
- Le service worker (`vite-plugin-pwa`, injectManifest) se limite au Web Push, au `notificationclick` vers une route profonde et à une page de repli hors ligne, sans cache de données ni file de gestes hors ligne.
