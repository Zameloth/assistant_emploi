# L'app de suivi s'authentifie par l'identité Tailscale, sans login applicatif

L'app de suivi n'a ni compte, ni mot de passe, ni session. Elle suit la convention du homelab (ADR 0006 de `self-host`) : l'accès est contrôlé au niveau réseau. Le container web publie son port sur `127.0.0.1` seulement, sans route Traefik ni Cloudflare, et `tailscale serve` le sert sur un port HTTPS dédié d'aspire. La policy du tailnet n'ouvre ce port qu'aux appareils de Théo, et un test `deny` vérifie que les proches (`autogroup:shared`) n'y ont pas accès. En défense en profondeur, FastAPI exige l'en-tête `Tailscale-User-Login`, que Serve écrase à chaque requête, égal au login configuré de Théo, et refuse tout le reste en 403 (échec fermé). Ce contrôle protège d'un processus de l'hôte ou d'un container du réseau du Projet qui forgerait l'en-tête, pas du réseau lui-même.

## Considered Options

- **Login applicatif** : rejeté. Théo est le seul utilisateur, l'ACL exclut déjà tout le reste, et un login ajoute de la friction sur la PWA iPhone sans apporter de sécurité réelle.
- **Exposition publique par Cloudflare, avec login** : rejeté. Les données réelles (Candidatures, emails, Dépôt emploi) et le geste d'envoi d'email ne seraient alors protégés que par un mot de passe.
- **Instance unique multi-tenant, pour servir aussi une démo** : rejeté. Le Dépôt emploi (ADR 0001), Proton Bridge, Postgres et les abonnements push supposent un seul utilisateur. La démo est une instance séparée, avec des données synthétiques, lancée en local et montrée par vidéo et GIFs. Aucune instance publique n'est prévue (amendé par ADR 0004).

## Consequences

- L'auth est un mode choisi par configuration (`AUTH_MODE`), et non un système de comptes : `tailscale` par défaut, donc toute config absente ou erronée donne le mode strict ; `dev` (identité fixe, warning au démarrage) n'est activé que par la config locale, et un test vérifie que le `compose.yml` déployé ne le fixe jamais ; `demo` donne l'identité fixe du persona de démo et impose les adaptateurs factices (Dépôt, IMAP, SMTP, push) : le démarrage échoue si un vrai chemin de Dépôt emploi ou un identifiant IMAP est configuré (échec fermé, voir ADR 0004).
- **CSRF** : l'identité est ambiante, donc un site tiers ouvert dans le navigateur de Théo pourrait déclencher un geste (envoi d'email, transition de Candidature). L'API n'accepte que du `application/json`, ce qui force un preflight CORS que l'app ne permet pas, et refuse toute requête non-GET dont `Sec-Fetch-Site` n'est pas `same-origin` (repli sur la comparaison de `Origin`). Pas de jeton CSRF.
- Seules `/healthz` et `/metrics` sont exemptées, par une liste fixe dans le code, pour le healthcheck Docker et le scrape Prometheus. `/metrics` n'expose aucune donnée personnelle (pas de nom d'entreprise en label).
- Le modèle n'a pas de notion d'utilisateur. Les abonnements Web Push sont stockés dans Postgres, un par appareil (endpoint, clés, libellé, dernier succès), et supprimés sur une réponse 404/410 du service de push. Les clés VAPID sont des secrets du déploiement.
