# L'app de suivi s'authentifie par l'identité Tailscale, sans login applicatif

L'app de suivi n'a ni compte, ni mot de passe, ni session. Elle suit la convention du homelab (ADR 0006 de `self-host`) : l'accès est contrôlé au niveau réseau. Le container web publie son port sur `127.0.0.1` seulement, sans route Traefik ni Cloudflare, et `tailscale serve` le sert sur un port HTTPS dédié d'aspire. La policy du tailnet n'ouvre ce port qu'aux appareils de l'utilisateur, et un test `deny` vérifie que les proches (`autogroup:shared`) n'y ont pas accès. En défense en profondeur, FastAPI exige l'en-tête `Tailscale-User-Login`, que Serve écrase à chaque requête, égal au login configuré de l'utilisateur, et refuse tout le reste en 403 (échec fermé). Ce contrôle protège d'un processus de l'hôte ou d'un container du réseau du Projet qui forgerait l'en-tête, pas du réseau lui-même.

## Considered Options

- **Login applicatif** : rejeté. L'utilisateur est le seul utilisateur, l'ACL exclut déjà tout le reste, et un login ajoute de la friction sur la PWA iPhone sans apporter de sécurité réelle.
- **Exposition publique par Cloudflare, avec login** : rejeté. Les données réelles (Candidatures, emails, Dépôt emploi) et le geste d'envoi d'email ne seraient alors protégés que par un mot de passe.
- **Instance unique multi-tenant, pour servir aussi une démo** : rejeté. Le Dépôt emploi (ADR 0001), Proton Bridge, Postgres et les abonnements push supposent un seul utilisateur. La démo est une instance séparée, avec des données synthétiques, lancée en local et montrée par vidéo et GIFs. Aucune instance publique n'est prévue (amendé par ADR 0004).

## Consequences

- L'auth est un mode choisi par configuration (`AUTH_MODE`), et non un système de comptes : `tailscale` par défaut, donc toute config absente ou erronée donne le mode strict ; `dev` (identité fixe, warning au démarrage) n'est activé que par la config locale, et un test vérifie que le `compose.yml` déployé ne le fixe jamais ; `demo` donne l'identité fixe du persona de démo et impose les adaptateurs factices (Dépôt, IMAP, SMTP, push) : le démarrage échoue si un vrai chemin de Dépôt emploi ou un identifiant IMAP est configuré (échec fermé, voir ADR 0004).
- **CSRF** : l'identité est ambiante, donc un site tiers ouvert dans le navigateur de l'utilisateur pourrait déclencher un geste (envoi d'email, transition de Candidature). L'API n'accepte que du `application/json`, ce qui force un preflight CORS que l'app ne permet pas, et refuse toute requête non-GET dont `Sec-Fetch-Site` n'est pas `same-origin` (repli sur la comparaison de `Origin`). Pas de jeton CSRF.
- Seules `/healthz` et `/metrics` sont exemptées, par une liste fixe dans le code, pour le healthcheck Docker et le scrape Prometheus. `/metrics` n'expose aucune donnée personnelle (pas de nom d'entreprise en label).
- Le modèle n'a pas de notion d'utilisateur. Les abonnements Web Push sont stockés dans Postgres, un par appareil (endpoint, clés, libellé, dernier succès), et supprimés sur une réponse 404/410 du service de push. Les clés VAPID sont des secrets du déploiement.

## Amendement du 2026-12-08 : l'identité n'est crue que de `tailscale serve`

Le login de l'utilisateur n'est pas un secret : il figure dans la policy du tailnet. Contrôler la seule valeur de l'en-tête ne protège donc d'aucun container qui joint web, ni de ceux du Projet, ni de la sonde de `self-host` (Déploiement du Projet sur aspire, [#73](https://github.com/Zameloth/assistant_emploi/issues/73)). La phrase « Ce contrôle protège […] d'un container du réseau du Projet qui forgerait l'en-tête » était fausse dès que le login est connu.

- `SOURCES_IDENTITE` (IP ou réseaux, séparés par des virgules) restreint les sources dont l'en-tête est cru : l'IP du pair TCP doit être dans l'une d'elles, sinon 403. Uvicorn est lancé sans proxy-headers (`--no-proxy-headers`) : `scope["client"]` est toujours le pair TCP, aucun `X-Forwarded-For` ne le réécrit.
- Sur aspire, le réseau `default` du Projet a un sous-réseau fixé (`10.144.73.0/24`, dans `compose.aspire.yml`), et `SOURCES_IDENTITE` vaut sa passerelle, `10.144.73.1`. Le port publié sur `127.0.0.1`, celui que sert `tailscale serve`, arrive par cette passerelle. `gw_priority` épingle ce réseau comme celui des ports publiés, quel que soit l'ordre des noms des réseaux. Un container (worker, depot, bridge, blackbox) arrive avec sa propre IP. Reste exposé : un processus de l'hôte qui joint `127.0.0.1:8444`, comme avant.
- La valeur est écrite dans `compose.aspire.yml`, pas dans le `.env` : elle ne peut pas être oubliée sur aspire. Sans cette surcharge, web n'est sur aucun réseau partagé.
- Une valeur illisible empêche le démarrage (échec fermé).
- `/healthz` et `/metrics` restent exemptées, de toute source : la sonde vient du réseau `sondes-projets` de `self-host`.

## Amendement du 2026-12-08 (bis) : sources vides refusées, durcissement

Décidé à la contre-revue de sécurité de [#73](https://github.com/Zameloth/assistant_emploi/issues/73).

- **Échec fermé** : en mode `tailscale`, web refuse de démarrer si `SOURCES_IDENTITE` est vide, avec un message qui dit quoi mettre. La valeur explicite `*` (réseaux `0.0.0.0/0` et `::/0`) accepte toute source : c'est celle du `.env.example`, pour le développement et l'essai sur iPhone derrière un `tailscale serve` du poste. Sur aspire, `compose.aspire.yml` fixe la passerelle et l'emporte sur toute valeur du `.env`.
- Un pair inconnu (`client` absent du scope) et une IPv4 mappée en IPv6 sont refusés : uvicorn n'écoute qu'en IPv4, la passerelle n'arrive jamais sous cette forme, et l'égalité avec les sources écrites reste stricte.
- Un refus pour source non fiable alors que l'en-tête est présent, donc une tentative de forge, est journalisé en warning avec l'IP source et le chemin, jamais l'en-tête.
- Sur aspire, les containers du Projet perdent `NET_RAW` et tournent en `no-new-privileges` : un container compromis ne peut pas usurper la passerelle par ARP spoofing.
- Reste cru : un processus de l'hôte qui joint `127.0.0.1:8444`. self-host n'a aucun container en `network_mode: host` ; ceux qui ont le socket Docker (Portainer, cAdvisor) valent déjà root sur l'hôte.

## Amendement du 2026-12-28 : l'origine de l'extension est acceptée

L'extension navigateur ([ADR 0006](0006-extension-navigateur-remplace-neko.md)) appelle l'API depuis sa propre origine, que le contrôle CSRF doit reconnaître.

- En plus de `same-origin`, l'API accepte une requête non-GET dont l'`Origin` est celle de l'extension (`moz-extension://<UUID>` ou `chrome-extension://<ID>`).
- L'origine est comparée **en entier** à une valeur configurée, jamais au seul schéma : accepter tout `moz-extension://` ouvrirait l'API à n'importe quelle extension installée. Firefox tire l'UUID au hasard pour chaque instance du navigateur ([MDN](https://developer.mozilla.org/en-US/docs/Mozilla/Add-ons/WebExtensions/manifest.json/web_accessible_resources)) : la valeur se règle donc par installation. Sans valeur configurée, aucune extension n'est acceptée (échec fermé).
- Le reste ne change pas : `Tailscale-User-Login` et `SOURCES_IDENTITE` sont toujours exigés, un corps doit être en `application/json`, et aucune autre origine n'est admise.
- **En-têtes relevés** dans [#123](https://github.com/Zameloth/assistant_emploi/issues/123), quand l'extension a la permission d'hôte sur l'app. Un POST porte toujours l'`Origin` de l'extension, mais `Sec-Fetch-Site` vaut `same-origin` sous Firefox et `none` sous Chromium. Il n'y a pas de preflight, donc aucune réponse CORS à prévoir. Sans la permission, la requête est `cross-site` et refusée.
- **`Sec-Fetch-Site: same-origin` ne suffit donc plus.** Le contrôle d'origine, où cet en-tête fait foi, laisse passer sous Firefox toute extension qui a accès à l'app. `Origin`, quand il est présent, doit être vérifié même dans ce cas : celui de l'app ou celui de l'extension configurée, rien d'autre. Fait dans [#125](https://github.com/Zameloth/assistant_emploi/issues/125) : les origines de l'extension se règlent dans `ORIGINES_EXTENSION`, une par navigateur, et une valeur illisible empêche le démarrage. `PUBLIC_ORIGIN` doit donc être exacte : fausse, elle refuse aussi les gestes de la SPA. Sans elle, une requête `same-origin` n'est comparée qu'à l'hôte demandé, car uvicorn ne connaît pas le schéma servi.
- Les gestes de la SPA affichée dans le panneau ne sont pas concernés : ils partent de l'origine de l'app. La SPA lit `ORIGINES_EXTENSION` (`GET /api/navigateur`) pour savoir à quel panneau parler par `postMessage`.
