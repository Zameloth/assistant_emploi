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

En mode `tailscale` (défaut), web refuse de démarrer sans `SOURCES_IDENTITE` : le `.env.example` la met à `*` (toute source). Pour essayer la PWA sur iPhone, servir le port local par `tailscale serve` sur le poste, avec `TAILSCALE_LOGIN` égal au login tailnet et `PUBLIC_ORIGIN` égal à l'URL servie ; `SOURCES_IDENTITE=*` suffit en local, jamais sur aspire.

Les migrations ne tournent jamais au démarrage de `web` : le service `migrate` est derrière le profil `migrate` et se lance à la main après chaque nouvelle migration.

### Messagerie (Proton Bridge)

Le container `bridge` est un Proton Mail Bridge headless dont rien ne dépend : `up --wait` réussit sans compte connecté, et la Relève IMAP échoue alors (son heartbeat vieillit ; sur aspire, l'alerte `BridgeInjoignable` part). Premier login, à faire une fois à la main :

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

### Extension navigateur

L'extension (ADR 0006) est un projet à part dans [`extension/`](extension/README.md) : développement, builds Firefox et Chrome, signature AMO.

## Déploiement

L'assistant tourne sur aspire, Projet permanent `assistant-emploi` du Catalogue de `self-host`, le dépôt (privé) du homelab. Chaque commit sur `main` y est déployé par le timer de `self-host`, qui écrit le `.env` à la racine du clone (déchiffré depuis ses secrets sops) puis lance :

```sh
docker compose build --pull &&
docker compose --profile migrate run --rm migrate &&
docker compose up -d --remove-orphans &&
docker compose up -d --wait postgres depot web worker
```

Le dernier `up` n'attend que les services dont l'app dépend : un Bridge en échec, ou pas encore connecté, ne fait pas échouer le déploiement (voir « Messagerie »). Son image, en revanche, est construite par `build --pull` : un échec de compilation de Bridge fait échouer le passage.

Le `.env` d'aspire contient `COMPOSE_FILE=compose.yml:compose.aspire.yml`. Toutes les commandes de `self-host` (déploiement, sauvegarde, état, retrait) lisent ainsi `compose.aspire.yml` par-dessus le compose local :

- `web` rejoint le réseau externe `sondes-projets`, sous l'alias `assistant-emploi-web`, pour que blackbox sonde `/healthz` et que Prometheus lise `/metrics`. Eux seuls sont sur ce réseau ;
- le réseau du Projet a un sous-réseau fixé (`10.144.73.0/24`), et web ne croit l'en-tête `Tailscale-User-Login` que de sa passerelle, par où arrive le port publié que sert `tailscale serve` (`SOURCES_IDENTITE`, amendements de l'ADR 0003). Ce sous-réseau est hors des plages que Docker attribue par défaut ; s'il en chevauche un autre, `up` échoue sans rien ouvrir. Les containers perdent aussi `NET_RAW` et l'élévation par setuid ;
- `worker` rejoint le réseau externe `langfuse` (`LANGFUSE_BASE_URL=http://langfuse-web:3000`) ;
- `neko` et `pilote` (navigateur supervisé) sont durcis et redémarrent comme les autres ; `pilote` partage le réseau de neko, donc n'a pas de `networks`. L'interface de neko est sur `127.0.0.1:8445`. Le `.env` d'aspire doit donner `TAILSCALE_IP` (l'IP Tailscale de l'hôte, où neko publie son port WebRTC UDP 52000), `NEKO_PASSWORD` et `NEKO_PASSWORD_ADMIN` (deux mots de passe distincts, sans lesquels le compose refuse de se lire). Neko monte `Candidatures/` du clone et attend donc le service Dépôt ; neko et `pilote` se recréent ensemble : `up -d` ou `up -d neko pilote`, jamais `up -d neko` seul (`pilote` garderait l'ancien container de neko, ne pourrait plus redémarrer, et les ordres du navigateur s'accumuleraient). Un simple redémarrage de neko est rattrapé : `pilote` sort après une minute sans CDP et Docker le relance ;
- les containers permanents redémarrent après un reboot ;
- seul le volume `postgres-data` porte le label `self-host.sauvegarde`, et il est sauvegardé chaque nuit vers 4 h. Aucune tâche planifiée du worker ne tombe donc entre 3 h 45 et 4 h 15.

En local et en CI, seul `compose.yml` est lu, et aucun réseau externe n'est à créer. Pour essayer la surcharge d'aspire sur un poste : `docker network create sondes-projets && docker network create langfuse`, puis `COMPOSE_FILE=compose.yml:compose.aspire.yml docker compose up -d --wait`.

Sur aspire, `WEB_PORT=8444` publie `web` sur `127.0.0.1:8444`, que `tailscale serve` sert sur le port 8444 du tailnet, fermé aux Proches. Le port 8445 est réservé à Neko. Les variables du `.env` d'aspire et les gestes de mise en service sont documentés dans `self-host` (`docs/projet-assistant-emploi.md`).

## Contrôle anti-fuite

Le dépôt est public : aucune donnée personnelle ne doit y entrer (ADR 0004). Une fois par clone, installer le framework [pre-commit](https://pre-commit.com/) puis ses hooks :

```sh
uv tool install pre-commit
pre-commit install
```

Chaque commit lance alors :

- `liste-interdite` : génère depuis le Dépôt emploi (`DEPOT_EMPLOI_PATH`, par défaut `~/Documents/emploi`) la liste des noms et coordonnées de `profil.tex`, des entreprises (dossiers de `Candidatures/`, `INVENTAIRE.md`) et des contacts des `suivi.yaml`, puis refuse tout diff indexé qui en contient une entrée, sans tenir compte de la casse ni des accents. La liste est écrite dans `~/.cache/assistant-emploi/` (`ASSISTANT_EMPLOI_CACHE_DIR` pour changer le dossier), jamais dans le dépôt. Sans Dépôt emploi, le hook passe avec un avertissement : il ne protège alors pas.
- `gitleaks` : détecte les secrets. Il tourne aussi en CI, sur tout l'historique.

En CI, `tests/anti_fuite/` vérifie en plus `tests/fixtures/` et `extension/` : email hors allowlist (`example.com` ; domaines supplémentaires, un par ligne, dans `tests/fixtures/allowlist.txt`), numéro de téléphone, paramètre d'URL de type jeton (`token=`, `sig=`, etc.).

## Licence

MIT
