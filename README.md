# Assistant emploi

Assistant de recherche d'emploi : il découvre les Offres, évalue leur Adéquation, prépare le Dossier de candidature, suit chaque Candidature et prépare les Entretiens. L'assistant propose, il ne décide ni ne soumet jamais.

La conception est décrite dans [`docs/architecture.md`](docs/architecture.md), le vocabulaire dans [`GLOSSARY.md`](GLOSSARY.md) et les décisions dans [`docs/adr/`](docs/adr/).

## Développement

Prérequis : [uv](https://docs.astral.sh/uv/) et Docker avec Compose.

Copier la configuration locale, puis construire, migrer et démarrer :

```sh
cp .env.example .env
docker compose build
docker compose --profile migrate run --rm migrate
docker compose up -d --wait
curl -i http://127.0.0.1:8000/healthz   # ou le WEB_PORT de .env
```

Les migrations ne tournent jamais au démarrage de `web` : le service `migrate` est derrière le profil `migrate` et se lance à la main après chaque nouvelle migration.

Tests et lint, sans Docker :

```sh
uv sync
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Créer une migration après avoir modifié les modèles SQLAlchemy :

```sh
uv run alembic revision --autogenerate -m "description"
```

## Licence

MIT
