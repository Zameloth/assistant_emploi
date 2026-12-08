# Spec d'architecture

Cette spec rassemble les décisions de la [carte de conception](https://github.com/Zameloth/assistant_emploi/issues/1) en une vue d'implémentation. Elle ne les redit pas en détail : chaque section renvoie au ticket qui fait foi. Le vocabulaire est celui de `GLOSSARY.md`, et les décisions structurantes sont dans `docs/adr/`.

Le backlog d'implémentation est l'issue [Backlog v1 de l'assistant](https://github.com/Zameloth/assistant_emploi/issues/30) et ses sous-issues `ready-for-agent` et `ready-for-human`.

## Vue d'ensemble

L'assistant découvre les Offres, évalue leur Adéquation, prépare le Dossier de candidature, suit chaque Candidature et prépare les Entretiens. Théo valide chaque étape : l'assistant propose, il ne décide ni ne soumet jamais.

```
 Sources (emails d'alerte)        Entreprises cibles (API ATS, endpoints de site carrière)
            │ IMAP (Bridge)                         │ polling 2 h, 8 h–20 h
            └──────────────┬────────────────────────┘
                           ▼
                 collecte : Offre canonique + Apparitions (déduplication en cascade)
                           ▼
                 adequation : Pré-tri ──► texte complet ──► Adéquation complète
                           ▼
          notifications : Digest quotidien, Alerte immédiate (Web Push)
                           ▼
          app de suivi : Tri ──► « Je postule » ──► Candidature « en préparation »
                           ▼
          redaction : Variante CV, \motivation, Réponses ──► Passe de vérification ──► Relecture ──► « prête »
                           ▼
          Envoi par Théo (vue Envoi, navigateur supervisé) ──► suivi : Relances, Entretiens, Issue
                           ▼
          entretien : Fiche d'entretien, Débrief
```

## Processus et containers

Un **monolithe modulaire Python** : un package, une image, plusieurs commandes ([Architecture de l'assistant](https://github.com/Zameloth/assistant_emploi/issues/10)). Tout tourne sur aspire, dans le Projet permanent `assistant-emploi` du Catalogue de `self-host` ([Déploiement sur le homelab](https://github.com/Zameloth/assistant_emploi/issues/20)).

| Container | Rôle | Dépend de |
|---|---|---|
| `postgres` | Offres, Apparitions, Adéquations, Labels du live set, file de travaux, cache du suivi, abonnements push, heartbeats, coûts LLM | – |
| `depot` | **service Dépôt** : seul détenteur du clone du Dépôt emploi, avec TeX Live ; façade MCP et API HTTP interne (ADR 0001), non publiée hors du réseau du Projet | – |
| `web` | FastAPI : API de l'app, SPA React servie en statique, `/metrics`, `/healthz` | postgres, depot |
| `worker` | tâches planifiées et file de travaux (`procrastinate`) : collecte, Pré-tri, Adéquation, Digest, Relève IMAP, rédaction, Fiches d'entretien | postgres, depot |
| `migrate` | `alembic upgrade head`, derrière `profiles: [migrate]`, jamais au démarrage de web ou worker | postgres |
| `bridge` | Proton Mail Bridge headless (image construite depuis les sources de Proton (`docker/bridge/` : tag et commit épinglés, bases Go et Debian bookworm épinglées par condensat, utilisateur non root), healthcheck sur le port IMAP qui n'exige aucun compte connecté) ; rien n'attend Bridge, `up --wait` réussit sans compte connecté ; premier login : `docker compose run --rm bridge init` | – |
| `neko` | Chromium persistant streamé en WebRTC (navigateur supervisé) | – |
| `pilote` | même image que worker ; pilote le CDP de neko sur `localhost:9222` (`network_mode: service:neko`) | postgres, neko |

Ordre de démarrage par `depends_on: condition: service_healthy` : postgres et depot (clone au premier démarrage), puis web et worker. Le `/healthz` de depot ne mesure que la vivacité (processus en marche, clone valide) : un conflit au rebase ne l'affecte pas, pour ne pas empêcher web et worker de démarrer. Exposition par `tailscale serve` uniquement : 8444 (web), 8445 (neko), 8446 (Langfuse, hors Projet). Rien de public. Sur aspire, `compose.aspire.yml` (choisi par `COMPOSE_FILE` dans le `.env` qu'écrit `self-host`) branche `web` sur le réseau `observabilite` (alias `assistant-emploi-web`, sonde blackbox de `/healthz`) et `worker` sur `langfuse`, et labellise pour la sauvegarde nocturne le seul volume `postgres-data` ; voir « Déploiement » dans le README.

## Stack

- **Python 3.13**, `uv`, `ruff`, `pytest`. FastAPI, Pydantic v2, SQLAlchemy 2 et Alembic, `procrastinate` pour la file (sans Redis). Ces choix par défaut sont réversibles et n'ont pas d'ADR.
- **Agents** : PydanticAI sur OpenRouter, sorties typées, deux étages de modèles configurables (`triage` bon marché, `redaction` fort), traces OTel vers Langfuse ([Modèles et briques d'agent](https://github.com/Zameloth/assistant_emploi/issues/4)). Le coût de chaque appel, renvoyé par OpenRouter, est enregistré dans Postgres par étage.
- **Front** : SPA React + Vite + TypeScript dans `frontend/`, servie par FastAPI sur la même origine (ADR 0002) ; client TS généré depuis l'OpenAPI (`openapi-typescript` + `openapi-fetch`), vérifié en CI ; TanStack Query et Router ; Tailwind, shadcn/ui, Motion ; `vite-plugin-pwa` en injectManifest, service worker limité au push ([Technologie front de la PWA](https://github.com/Zameloth/assistant_emploi/issues/15)).

## Modules

Les modules sont des frontières de code dans `src/assistant_emploi/`, pas des services. Chacun expose une interface étroite et reçoit ses dépendances externes par des ports.

| Module | Responsabilité | Tickets de référence |
|---|---|---|
| `depot` | cœur du service Dépôt (clone, verrou, pull, commit, push, compilation), façade MCP, API interne, client HTTP de cette API | ADR 0001, [#10](https://github.com/Zameloth/assistant_emploi/issues/10) |
| `collecte` | Offre canonique et Apparitions, déduplication, enrichissement par lien (API ATS, Workday CXS), polling des Entreprises cibles, lecture des emails d'alerte | [#2](https://github.com/Zameloth/assistant_emploi/issues/2), [#23](https://github.com/Zameloth/assistant_emploi/issues/23), [#26](https://github.com/Zameloth/assistant_emploi/issues/26) |
| `adequation` | Critères éliminatoires, Pré-tri, Adéquation complète, score calculé par le code, drapeau d'incohérence, vérification des citations | [#6](https://github.com/Zameloth/assistant_emploi/issues/6) |
| `suivi` | cycle de l'Offre (Tri : pile, gestes, passage en « ignorée »), création de la Candidature, machine à états de la Candidature, événements, délais, Suggestions « À confirmer », vue Envoi et « Je l'ai envoyé » ([#63](https://github.com/Zameloth/assistant_emploi/issues/63)), cache des `suivi.yaml`, import des Candidatures passées depuis `Candidatures/INVENTAIRE.md` (`python -m assistant_emploi.suivi.import_candidatures [--dry-run]`, [#48](https://github.com/Zameloth/assistant_emploi/issues/48)) | [#7](https://github.com/Zameloth/assistant_emploi/issues/7) |
| `messagerie` | Relève IMAP (réception, Alertes, Envoyés) par UID et UIDVALIDITY, messages et curseurs dans Postgres, filtre déterministe, détection des transitions, envoi SMTP ou brouillon `APPEND` | [#10](https://github.com/Zameloth/assistant_emploi/issues/10) |
| `redaction` | Variante CV, `\motivation`, lettre en texte, Réponses, Passe de vérification, vérifications déterministes, Tours de relecture | [#8](https://github.com/Zameloth/assistant_emploi/issues/8), [#17](https://github.com/Zameloth/assistant_emploi/issues/17) |
| `entretien` | Fiche d'entretien, recherche web citée, Débrief | [#27](https://github.com/Zameloth/assistant_emploi/issues/27) |
| `notifications` | Digest (tâche `digest`, `DIGEST_HEURE`, lignes complémentaires des autres modules par `SECTIONS_DIGEST`), Alerte immédiate (travail `notifications.alerte_immediate`, mis en file par le travail d'Adéquation, réessayé tant qu'aucun appareil ne l'a reçue), Présentation des Offres (le Digest n'annonce que les nouvelles), autres pushs, abonnements Web Push | [#12](https://github.com/Zameloth/assistant_emploi/issues/12) |
| `navigateur` | commandes du `pilote` : ouvrir un onglet, lire les Questions de formulaire du DOM, pré-remplir | [#3](https://github.com/Zameloth/assistant_emploi/issues/3), [#18](https://github.com/Zameloth/assistant_emploi/issues/18) |
| `evaluation` | golden set (Offres à labelliser à l'aveugle dans l'onglet Labels, Labels écrits dans `evaluation/golden_set/` par le service Dépôt, rapport de stratification, mode cohérence, import des `annonce.md` par `python -m assistant_emploi.evaluation.importer`), Offres d'alerte tirées au sort (`evaluation.alerte_aveugle`, [#87](https://github.com/Zameloth/assistant_emploi/issues/87) : tirage déterministe, 15 % au plus 3 par Source et par jour jusqu'à `CIBLE_OFFRES_ALERTE`, appelé par la lecture des alertes ([#88](https://github.com/Zameloth/assistant_emploi/issues/88), pas encore branchée) ; montrées au Tri sans score, Verdict, Alerte immédiate ni rang jusqu'au Label go/no-go écrit dans le golden set, avec une notification neutre « Une Offre à labelliser » ; fuite de timing acceptée : l'Offre éliminée au Pré-tri a une Adéquation plus courte, donc elle est notifiée et entre au Tri plus tôt ; le Dépôt l'emporte sur la base, rattrapé par la tâche planifiée `devoilement_des_labels` et non par les GET du Tri), Labels du live set (écrits par le Tri via `evaluation.live_set`), campagnes `make eval` et `make eval-redaction`, Lettres piégées, Comparaison à l'aveugle | [#9](https://github.com/Zameloth/assistant_emploi/issues/9), [#14](https://github.com/Zameloth/assistant_emploi/issues/14) |
| `worker` | application `procrastinate`, tâches planifiées (cron Europe/Paris, hors fenêtre de sauvegarde 3 h 45 à 4 h 15), reprise des travaux abandonnés ; chaque tâche planifiée réussie met à jour son heartbeat | [#10](https://github.com/Zameloth/assistant_emploi/issues/10) |
| `exploitation` | heartbeats, métriques `/metrics`, rapport mensuel | [#21](https://github.com/Zameloth/assistant_emploi/issues/21) |
| `anti_fuite` | outillage de dev : hook pre-commit à liste interdite et scan des fixtures | [#32](https://github.com/Zameloth/assistant_emploi/issues/32) |
| `llm` | socle des agents PydanticAI : étages `triage` et `redaction`, prompts versionnés, préfixe mis en cache, journal des coûts par étage et par tâche, traces vers Langfuse, cassettes | [#4](https://github.com/Zameloth/assistant_emploi/issues/4), [#37](https://github.com/Zameloth/assistant_emploi/issues/37) |
| `web` | routes FastAPI, auth, CSRF | ADR 0003, [#16](https://github.com/Zameloth/assistant_emploi/issues/16) |

### Ports et adaptateurs

Chaque port a un adaptateur réel et un adaptateur factice. Les tests, la CI et le mode `demo` n'utilisent que les factices.

| Port | Réel | Factice |
|---|---|---|
| `Depot` (API interne) | `ClientDepot`, client HTTP du service Dépôt | `depot_factice` : le persona poussé dans un dépôt git nu temporaire, servi par le vrai cœur |
| `Messagerie` | `MessagerieImap` : IMAP (STARTTLS) vers Bridge, lecture seule ; SMTP et `APPEND` viendront avec l'envoi | `MessagerieFactice` : boîte en mémoire alimentée par les fixtures `.eml` |
| `Push` | Web Push (VAPID) | journal en mémoire |
| `SourceModeles` (LLM) | `OpenRouter` via PydanticAI | `Cassettes` JSON (clé : hash de la forme canonique de la requête, soit modèle, réglages, messages et outils), erreur explicite nommant le prompt sur un cache miss ; mode enregistrement |
| `RechercheWeb` | plugin web d'OpenRouter | résultats figés |
| `Ats` / `SiteCarriere` | HTTP vers les API publiques et les endpoints de front | réponses enregistrées |
| `Horloge` | temps réel, Europe/Paris | horloge réglable, pour les délais en jours ouvrés |

### Service Dépôt : synchronisation et conflits

Un verrou unique sérialise toutes les opérations sur le clone : lectures, pulls, écritures. Le service tire le Dépôt emploi toutes les 5 minutes et avant chaque écriture (`fetch` puis rebase des commits locaux non poussés), commite seulement les chemins que l'écriture désigne et pousse. Un push doublé par Théo est rebasé et repoussé aussitôt ; un autre refus (authentification, réseau) laisse le commit en attente de la synchronisation suivante. Chaque commande git a un délai (`DEPOT_TIMEOUT_GIT`) et ssh vérifie strictement l'hôte (`DEPOT_KNOWN_HOSTS`).

Sur un conflit au rebase, rien n'est forcé ni perdu : le rebase est abandonné, les commits locaux sont sauvés sur une nouvelle branche `assistant/conflit-<sha court>` poussée au distant, puis la branche principale du clone revient sur l'amont, pour que les lectures suivent Théo. Les écritures restent bloquées tant que cette branche existe sur le distant sans être fusionnée : Théo la fusionne ou la supprime, et la synchronisation suivante lève le blocage. Si la branche ne peut pas être poussée, le clone garde ses commits locaux et reste bloqué. Le blocage se lit dans `/etat` (API interne) et dans les jauges `depot_ecritures_bloquees` et `depot_commits_en_attente` de `/metrics`, jamais dans `/healthz`, qui n'expose aucun chemin.

Les ports transverses vivent à la racine du package : `horloge.py` (port `Horloge` et ses deux adaptateurs) et `jours_ouvres.py` (calcul des jours ouvrés français, fériés compris). Les ports propres à un module restent dans ce module.

### Relève IMAP

La tâche planifiée `releve_imap` (toutes les 10 minutes de 6 h à 22 h 55, donc hors fenêtre de sauvegarde) ouvre une seule connexion IMAP à Bridge, lit la boîte de réception (`INBOX`), `Folders/Alertes` et les Envoyés (`Sent`) par lots (un `FETCH` groupé), au-delà du dernier UID vu de chaque dossier (`curseur_releve`, valable pour une UIDVALIDITY), et n'écrit en base qu'en transactions courtes, après avoir lu le lot. Si Bridge renumérote un dossier, il est relu et les messages déjà stockés sont reconnus à leur empreinte (Message-ID, à défaut un condensé de la date, de l'expéditeur, des destinataires et de l'objet). Chaque message est stocké (`message_releve` : métadonnées, corps texte et corps HTML, dont les liens que le texte omet souvent) avec un statut : `a_traiter` (réception, pour la détection des transitions), `en_attente_de_lecture` (Alertes : leur lecture Source par Source relève de [#29](https://github.com/Zameloth/assistant_emploi/issues/29)), `envoye`, ou `ecarte`. Un mail mal formé (date illisible, jeu de caractères inconnu, octets nuls) est stocké quand même, avec la date de réception du serveur et une `anomalie` : il ne bloque jamais la Relève. Le filtre déterministe ne touche que la boîte de réception : il écarte les adresses d'envoi de Proton (sous-domaines de `proton.me`, `contact@proton.me`, `news.`, `offer.` et `notify.protonvpn.com`, d'après sa page sur l'hameçonnage ; jamais les adresses personnelles, dont des recruteurs se servent) et celles de `MESSAGERIE_EXPEDITEURS_ECARTES` ; un message écarté garde ses métadonnées et le motif, pas son corps. La boîte n'est jamais modifiée (dossiers en lecture seule, `BODY.PEEK`). Bridge injoignable ou non connecté : la tâche échoue, le worker continue et le heartbeat vieillit.

**Détection des transitions** (`worker`, tâche planifiée `detection_transitions`, trois minutes après chaque Relève) : chaque message `a_traiter` ou `envoye` est lu une fois (`traite_le`), rattaché à une Candidature (`dossier_rattache`, `rattache_par` : `regle` ou `llm`) et, s'il est reçu, classé (`classe`). Au tout premier passage, seuls les messages de moins de 7 jours sont lus (comme le premier passage du polling) ; les autres sont clos sans Suggestion ni appel LLM. Un message reçu se rattache par des règles, de la plus sûre à la moins sûre, la première qui trouve une Candidature gagnant : adresse d'un contact du `suivi.yaml`, domaine (qui porte le nom de l'entreprise ou celui d'un contact), nom de l'entreprise normalisée du cache dans l'**objet** (jamais le corps seul). Une seule Candidature : le message lui est rattaché. Zéro ou plusieurs : l'étage `triage` (prompt `classement_email`) départage les candidates des règles, ou toutes les Candidatures envoyées, et peut ne rien rattacher. Un email reçu devient une Suggestion de refus, d'Entretien (avec la date et le type que l'email donne), de réponse, d'accusé de réception (jamais doublé, ni par le journal ni par une Suggestion en attente) ou de profil transmis ; sur une Candidature « sans réponse », un Entretien proposé devient une réouverture, et un refus un refus. Une simple réponse tardive sur une Candidature « sans réponse » ne la rouvre pas : la machine à états de [#7](https://github.com/Zameloth/assistant_emploi/issues/7) ne rouvre que par un Entretien ou un refus, la Suggestion `reponse` n'ajoute donc que l'événement au journal. Les Envoyés ne passent jamais par le LLM et ne se rattachent que par leur destinataire (contact du suivi ou domaine de l'entreprise), jamais par un nom cité : un email à un proche qui parle de l'entreprise n'est pas pour elle. Un email à une Candidature « prête » est un Envoi par email (Source : celle de l'Offre) ; à une Candidature envoyée ou « sans réponse », c'est une Relance (`relance_detectee`) si l'email date d'après l'Envoi et qu'**aucune réponse n'a été reçue avant lui** (événement `reponse` ou `entretien` au journal, ou email reçu rattaché classé refus, entretien ou réponse) ; sinon c'est un échange, sans Suggestion. Un échec du classement d'un message est journalisé et compté (`echecs_detection`) sans arrêter les autres ; au bout de 3 échecs il est clos (`ecart_detection`) et reste visible. Tout email reçu lu sans Suggestion (non rattaché, rattaché à une Candidature close, sans transition à confirmer, classement en échec) apparaît dans « Emails sans suite » d'À confirmer, avec sa Candidature le cas échéant. Rien n'est appliqué sans la confirmation de Théo, qui écrit par le service Dépôt (l'Envoi par email passe par `marquer_envoyee`, comme « Je l'ai envoyé »).

### Polling des Entreprises cibles

La tâche planifiée `polling_entreprises_cibles` (toutes les 2 h, de 8 h à 20 h) remet d'abord en file l'Adéquation des Offres du polling restées sans Adéquation (polling précédent interrompu), puis lit le board de chaque Entreprise cible à accès ATS de `entreprises_cibles.yaml` (les endpoints de site carrière attendent leur propre lecteur). La requête est conditionnelle quand l'ATS le permet : l'ETag du dernier board est renvoyé en `If-None-Match`, et un 304 évite de relire le board et le détail de ses Offres (Greenhouse, Lever, Ashby et SmartRecruiters répondent 304 ; chez SmartRecruiters, l'ETag ne couvre que la première page de la liste). Seules les Offres dont la clé ATS est inconnue sont enregistrées (avec leur texte complet, que l'Adéquation ne redemande pas à l'ATS), et leur Adéquation est mise en file board par board. Deux filtres de code, sans LLM, en écartent certaines avant le Pré-tri : elles sont enregistrées, pour être reconnues ensuite, avec leur motif (`ecartee_du_pre_tri`), mais pas mises en file. Une Offre dont le lieu est clairement hors de France (télétravail depuis l'étranger compris) est écartée ; un lieu en France, ambigu (« Remote », « EMEA ») ou vide est gardé, le Pré-tri tranchera. Au premier passage d'un board (jamais lu avec succès), seules les Offres publiées depuis 7 jours au plus, d'après la date que donne l'ATS, partent en file : les plus anciennes et celles sans date sont écartées ; les passages suivants mettent en file toute nouvelle Offre. les Offres revues repoussent leur dernière vue, pour la clé floue de déduplication. Un board en échec (ATS en panne, réponse illisible) est noté en erreur sans arrêter les suivants. Le client des ATS est partagé par le processus et espace ses appels entre fils.

`entreprises_cibles.yaml` est chargé strictement : une seule entrée invalide arrête le polling, plutôt que de passer l'entrée sous silence, car une entrée ignorée serait vue comme retirée du fichier et ne serait plus jamais ajoutée automatiquement ; l'erreur signale le fichier à corriger.

L'état technique de chaque entreprise est dans `etat_entreprise_cible` : présence au fichier, dernier polling, dernière erreur, ETag, état « cassée » (board en 404 ; une panne passagère n'est qu'une erreur), board vide depuis, ajout automatique et son annonce, retrait. Chaque polling accorde ces états au fichier sans jamais le modifier : une entreprise qui en disparaît (retirée ou renommée à la main) n'est plus présente, ne compte plus comme cassée et est notée retirée ; remise à la main, elle redevient présente. `exploitation.entreprises_cibles` lit ces états : le nombre d'entreprises cassées (métrique d'alerte), « suspecte » pour un board SmartRecruiters vide depuis 90 jours (SmartRecruiters répond à un slug inconnu par une liste vide, jamais 404 ; un board vide en France mais actif ailleurs n'est pas vide), « signalée » pour une entreprise sans Offre passant le Pré-tri depuis 90 jours. La métrique `/metrics` et le rapport mensuel qui les liront ne sont pas encore branchés ([#21](https://github.com/Zameloth/assistant_emploi/issues/21)).

**Offres disparues** ([#84](https://github.com/Zameloth/assistant_emploi/issues/84)) : après chaque lecture réussie et non vide d'un board, les Offres qu'il listait déjà (clé ATS du board, compteur `lectures_sans_offre` renseigné) et qui n'y figurent plus comptent une lecture sans l'Offre ; une Offre qui y figure met le compteur à zéro et n'est plus disparue. Au seuil (`LECTURES_AVANT_DISPARITION`, 3, réglable par `lectures_avant_disparition` ou la variable d'environnement du même nom), l'Offre est déclarée disparue (`disparue_le`, `disparue_de` : le board), puis n'est plus comptée. Un board vide (suspect ou non), un 304, un board inconnu, une panne de l'ATS ou une liste SmartRecruiters tronquée sont neutres : ils ne comptent pas et ne remettent rien à zéro. Un board listé deux fois dans `entreprises_cibles.yaml` n'est lu qu'une fois par tâche. Chaque lecture réussie et non vide suggère l'abandon (`suivi.suggestions.suggerer_abandons`) des Candidatures en préparation ou prêtes des Offres disparues du board. Une Offre que le board n'a jamais listée (collée à la main, même avec une URL d'ATS ; hors du filtre `country=fr` de SmartRecruiters ; non listée chez Ashby) ou vue par une alerte seulement ne disparaît jamais. L'Offre disparue reste dans le Tri, Quand l'Offre réapparaît, la Suggestion d'abandon encore en attente devient caduque ; une Suggestion confirmée ou écartée n'est pas touchée, et une Suggestion écartée n'est jamais reproposée, même à une deuxième disparition. Un board entièrement vidé ne donne aucune Suggestion d'abandon, ses Offres ne comptant pas comme absentes.

**Ajout automatique** (`worker.entreprises_cibles`, après l'Adéquation) : une Offre qui passe le Pré-tri et dont un lien révèle un ATS supporté fait ajouter son entreprise à `entreprises_cibles.yaml` (`ajout: automatique`, instance UE de Lever comprise) par un commit du service Dépôt, ajouté après la dernière entrée sans toucher au reste du fichier. Une entreprise qui a déjà un état, ou déjà au fichier, ne coûte ni écriture ni appel réseau ; pour SmartRecruiters, le détail de l'Offre doit confirmer le compte (même entreprise), et le nom retenu est celui du compte. L'ajout est noté en base avant le commit : un commit dont la réponse s'est perdue est confirmé par le polling suivant, un ajout jamais arrivé au fichier est oublié au bout d'une heure. Le Digest annonce chaque ajout présent au fichier une seule fois (« Nouvelle Entreprise cible : … »), noté quand un appareil l'a reçu. La fiche de l'Offre lit l'Entreprise cible en base et propose « Retirer des Entreprises cibles » : le retrait est noté avant le commit (annulé s'il échoue), retire les seules lignes de l'entrée, et l'ajout automatique ne la remet plus. Il n'y a jamais de retrait automatique.

## Données

### Dépôt emploi (privé, source de vérité)

Lu et écrit seulement par le service Dépôt. Le Dépôt l'emporte toujours sur le cache Postgres.

| Chemin | Contenu | Écrit par |
|---|---|---|
| `attentes.yaml` | Critères éliminatoires, poids, seuil de l'Alerte immédiate, délais (Relance, sans réponse, ignorée), prétentions (plancher, cible), disponibilité, heure du rappel d'Entretien | Théo |
| `entreprises_cibles.yaml` | Entreprises cibles, type d'accès (ATS et slug, instance régionale, endpoint de site carrière) | Théo, et l'assistant pour l'ajout automatique des ATS |
| `CLAUDE.md`, `projets/` | règles de style, liste « pas d'expérience », interdits stylistiques, Fiches projet | Théo ; l'assistant propose |
| `cv/`, `lettre_motivation/` | brouillons en préparation, non commités | service Dépôt |
| `Candidatures/<Entreprise>_<AAAA-MM-JJ>/` | `suivi.yaml`, `annonce.md`, PDF, `reponses.md`, `entretien_<date>_<type>.md` | service Dépôt |
| `evaluation/golden_set/`, `evaluation/redaction/` | Offres et Labels réels, Lettres piégées, Comparaisons | service Dépôt |
| `alertes/echantillons/` | `.eml` bruts, ignorés par git | Théo |

`suivi.yaml` porte l'état de la Candidature, l'Offre (URL, Source), la Variante CV, les drapeaux (`importee`), la date d'Envoi, la Source utilisée et un journal d'événements datés. Une Candidature passée importée ([#48](https://github.com/Zameloth/assistant_emploi/issues/48)) porte le drapeau `importee` : sa date d'Envoi est celle de l'inventaire (à défaut, le premier commit de son dossier), sa Source d'Envoi « inconnue », et elle n'a pas de contact, donc aucune Relance suggérée par les délais. Son passage à « sans réponse » est daté de l'Envoi plus `sans_reponse_jours` ; un refus, de date inconnue, du jour de l'import avec une note. Une ligne de l'inventaire sans dossier ni date n'est pas importée ; un dossier créé par l'assistant n'est jamais rapproché d'une ligne. L'import se fait par le service Dépôt en un seul commit (renommage des dossiers sans date et tous les `suivi.yaml`) ; un dossier qui a déjà un `suivi.yaml` n'est jamais réécrit, ce qui rend l'import rejouable.

### Postgres du Projet (sauvegardé)

Offres, Apparitions, Adéquations (critères, citations, score, Verdict, version du prompt et modèle), Labels du live set, Offres à labelliser du golden set et Labels de cohérence, état technique des Entreprises cibles (dernier polling, erreurs, ETag, état « cassée »), messages relevés et leur rattachement, Suggestions « À confirmer », cache des Candidatures, abonnements Web Push, heartbeats des tâches, coûts LLM, file `procrastinate`.

## Flux principaux

1. **Collecte** : une Offre arrive d'un email d'alerte, du polling d'une Entreprise cible ou d'une création manuelle (URL ou texte collé ; les champs entreprise, titre et ville que Théo n'a pas saisis viennent de l'API de l'ATS que l'URL révèle, du JSON-LD de la page, puis du Socle LLM à l'étage `triage` ; le contrat et le télétravail trouvés par ces mêmes sources sont stockés sur l'Offre canonique). Elle est dédupliquée en cascade (ID ATS `ats:slug:id`, puis ID Source, puis clé floue entreprise + titre + ville normalisés sur 30 à 45 jours) vers une Offre canonique, avec une Apparition par Source ; une nouvelle Apparition complète le contrat et le télétravail inconnus, sans écraser une valeur connue.
2. **Adéquation** : le Pré-tri applique les Critères éliminatoires sur le résumé. Une Offre non éliminée est enrichie (API ATS, Workday CXS), puis passe en Adéquation complète. Le contrat et le télétravail stockés sur l'Offre l'emportent sur ce que les passes extraient et ne sont pas redemandés au modèle. Une donnée manquante donne « inconnu », jamais une exclusion. Le code calcule le score ; un Verdict « postuler » avec un score au-dessus du seuil déclenche l'Alerte immédiate.
3. **Tri** : le Digest quotidien ouvre la pile de Tri. Les gestes « Pas intéressé », « Je vois plus tard » et « Je postule » écrivent les Labels du live set ([Interface de suivi](https://github.com/Zameloth/assistant_emploi/issues/13)).
4. **Dossier** : « Je postule » crée la Candidature « en préparation » et lance la génération dans le worker. Le Dossier passe par les vérifications déterministes et la Passe de vérification, puis un push « prêt à relire » ouvre la Relecture. « Marquer prête » exige un geste sur chaque signalement, copie les PDF et commite ([Dossier de candidature](https://github.com/Zameloth/assistant_emploi/issues/17)). Les Questions de formulaire, collées par Théo ou pré-chargées dès « en préparation » depuis Greenhouse (API publique) et Lever (formulaire public de l'Offre, l'API des postings ne les donnant pas), restent ouvertes jusqu'à l'Issue : chaque Réponse est générée dans sa limite de caractères avec les garde-fous de la lettre (vérifications déterministes, Passe de vérification, un geste sur chaque signalement), revérifiée après chaque retouche de Théo, puis validée par lui dans `reponses.md`. Les champs usuels, les Prétentions et la lettre en texte se calculent sans LLM ([#62](https://github.com/Zameloth/assistant_emploi/issues/62)).
5. **Envoi et suivi** : Théo envoie depuis la vue Envoi (ouverte par la carte d'une Candidature « prête », son panneau ou l'action Envoi d'À confirmer : lien de l'Offre, PDF du dossier par la feuille de partage, champs usuels, lettre en texte et Réponses à copier, ajout d'une Question) ou le navigateur supervisé, puis tape « Je l'ai envoyé ». Les champs usuels et la lettre en texte ne lisent que le Dépôt emploi : ils restent là pour une Candidature sans Dossier en base (importée), dont la vue dit pourquoi les Questions, Réponses et prétentions manquent. « Je l'ai envoyé » passe la Candidature à « envoyée » par le service Dépôt, en un commit : dans `suivi.yaml`, la date d'Envoi, la Source utilisée (pré-remplie par la Source de l'Offre ; un ATS n'en est pas une), la Variante CV (celle commitée à « prête » pour la Candidature, la plus récemment commitée s'il y en a plusieurs, sinon celle que le suivi nomme déjà, sinon aucune : `variante_cv` vide ne bloque jamais un Envoi), et au journal le `changement_etat` vers « envoyée » puis un événement `envoi`. Les PDF du dossier sont reconnus à leur titre (`CV *.pdf`, `Lettre de motivation *.pdf`), pas au nom actuel de `profil.tex`. Les emails reçus et envoyés deviennent des Suggestions de transition ou des événements, que Théo confirme dans « À confirmer ».
6. **Entretien** : la confirmation d'un Entretien génère sa Fiche d'entretien, puis la date passée propose un Débrief.

## Sécurité et données personnelles

- **Auth** (ADR 0003) : pas de login. `AUTH_MODE` vaut `tailscale` par défaut, avec l'en-tête `Tailscale-User-Login` exigé en échec fermé ; `dev` seulement par la config locale ; `demo` impose les adaptateurs factices. CSRF : JSON seulement, `Sec-Fetch-Site: same-origin` pour toute requête non-GET. Seules `/healthz` et `/metrics` sont exemptées.
- **Séparation code/données** (ADR 0004) : prompts en templates, données injectées par le service Dépôt, persona inventé pour les tests, la CI et la démo. Anti-fuite en couches : hook pre-commit à liste interdite générée depuis le Dépôt emploi, gitleaks, test CI des fixtures, relecture humaine des documents écrits depuis des données réelles.
- **Actions sortantes** : l'assistant n'envoie jamais un email, ne soumet jamais un formulaire et n'agit jamais derrière un compte candidat sans le geste explicite de Théo. Le polling des endpoints de site carrière respecte le robots.txt et s'arrête au premier 403, 429 ou challenge.

## Évaluation

- **Matching** ([#9](https://github.com/Zameloth/assistant_emploi/issues/9)) : golden set d'environ 60 Offres labellisées à l'aveugle, `make eval` vers une expérience Langfuse. Métriques : fausses éliminations du Pré-tri, rappel sur go, précision de l'Alerte immédiate, AUC du score, hygiène.
- **Stratification du golden set** : trois cibles disjointes, soit au moins 40 Offres en tout. ≥ 15 go ; ≥ 15 no-go, c'est-à-dire des Offres qui pourraient passer (aucun Critère éliminatoire) mais que Théo ne veut pas ; ≥ 10 éliminées, c'est-à-dire des no-go dont le motif est un Critère éliminatoire. Une éliminée ne compte donc pas dans les no-go. Le rapport de l'onglet Labels affiche aussi le total des no-go, éliminées comprises, à titre d'information, sans cible.
- **Rédaction** ([#14](https://github.com/Zameloth/assistant_emploi/issues/14)) : Lettres piégées pour la Passe de vérification, signal de relecture et Comparaison à l'aveugle pour la qualité, vérifications déterministes en CI.
- **Entretien** ([#27](https://github.com/Zameloth/assistant_emploi/issues/27)) : rappel des Questions probables d'après les Débriefs.
- La CI publique ne lance que des tests déterministes sur le jeu synthétique. Les campagnes avec LLM se lancent à la main.

## Exploitation

Quatre SLO sur 28 jours (Digest à l'heure, fraîcheur des Offres, lecture des alertes, génération du Dossier), mesurés depuis `/metrics`. Alertes par l'Alertmanager de `self-host` vers son bot Telegram. Post-mortems, journal des Régressions et rapport mensuel dans `docs/` ([Exploitation comme preuve de prod](https://github.com/Zameloth/assistant_emploi/issues/21)). Le Digest n'est pas planifié vers 4 h, l'heure de la sauvegarde.

## Hors de cette spec

La lecture des emails d'alerte Source par Source et le pré-remplissage du navigateur supervisé ATS par ATS attendent les échantillons d'emails : voir [Backlog : lecture des alertes et pré-remplissage par ATS](https://github.com/Zameloth/assistant_emploi/issues/29).
