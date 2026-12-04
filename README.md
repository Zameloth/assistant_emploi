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

### Messagerie (Proton Bridge)

Le container `bridge` est un Proton Mail Bridge headless dont rien ne dépend : `up --wait` réussit sans compte connecté, et la Relève IMAP échoue alors sans bruit (son heartbeat vieillit). Premier login, à faire une fois à la main :

```sh
docker compose stop bridge          # un seul Bridge à la fois sur le compte
docker compose run --rm bridge init
# à l'invite de Bridge : `login` (identifiants Proton, 2FA), puis `info`, puis `exit`
```

`info` affiche le nom d'utilisateur et le mot de passe propres à Bridge (pas ceux du compte Proton) : les copier dans `BRIDGE_UTILISATEUR` et `BRIDGE_MOT_DE_PASSE` du `.env`, puis `docker compose up -d bridge worker` (le worker relit alors son environnement). Le compte reste dans le volume `bridge-data` (le home de l'utilisateur `bridge`, UID 10001, le container ne tourne pas en root).

L'image est construite depuis les sources de Proton (`docker/bridge/`, compilation de quelques minutes au premier build) : Proton n'en publie pas, et l'image communautaire `shenxn/protonmail-bridge` n'est plus publiée sur Docker Hub depuis avril 2025. `BRIDGE_VERSION` et `BRIDGE_COMMIT` (le commit de ce tag) choisissent la version de Bridge ; les images de base sont épinglées par condensat.

Risque à connaître : Bridge range ses secrets dans un coffre `pass` dont la clé GPG est créée sans phrase de passe (`%no-protection`, dans `docker/bridge/gpgparams`), faute d'humain pour la saisir au démarrage. Quiconque lit le volume `bridge-data` peut donc déchiffrer le coffre et se faire passer pour Bridge : le volume se protège comme un secret (sauvegardes comprises). Un volume `bridge-data` créé par une version antérieure de l'image (qui tournait en root, home `/root`) n'est pas repris : refaire le premier login.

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

## Contrôle anti-fuite

Le dépôt est public : aucune donnée personnelle ne doit y entrer (ADR 0004). Une fois par clone, installer le framework [pre-commit](https://pre-commit.com/) puis ses hooks :

```sh
uv tool install pre-commit
pre-commit install
```

Chaque commit lance alors :

- `liste-interdite` : génère depuis le Dépôt emploi (`DEPOT_EMPLOI_PATH`, par défaut `~/Documents/emploi`) la liste des noms et coordonnées de `profil.tex`, des entreprises (dossiers de `Candidatures/`, `INVENTAIRE.md`) et des contacts des `suivi.yaml`, puis refuse tout diff indexé qui en contient une entrée, sans tenir compte de la casse ni des accents. La liste est écrite dans `~/.cache/assistant-emploi/` (`ASSISTANT_EMPLOI_CACHE_DIR` pour changer le dossier), jamais dans le dépôt. Sans Dépôt emploi, le hook passe avec un avertissement : il ne protège alors pas.
- `gitleaks` : détecte les secrets. Il tourne aussi en CI, sur tout l'historique.

En CI, `tests/anti_fuite/` vérifie en plus `tests/fixtures/` : email hors allowlist (`example.com` ; domaines supplémentaires, un par ligne, dans `tests/fixtures/allowlist.txt`), numéro de téléphone, paramètre d'URL de type jeton (`token=`, `sig=`, etc.).

## Licence

MIT
