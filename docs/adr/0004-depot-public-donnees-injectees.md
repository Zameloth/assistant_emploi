# Le dépôt de l'assistant est public dès le premier commit, les données personnelles sont injectées depuis le Dépôt emploi

Le dépôt de l'assistant est public, sous licence MIT, depuis ses débuts : code, issues, prototypes et recherches compris, pour montrer le processus de conception. Il ne contient aucune donnée réelle sur l'utilisateur. Les prompts sont des templates : le Profil, les Attentes, les Fiches projet, les lettres passées données en exemples de style, la liste « pas d'expérience », le golden set et les Labels restent dans le Dépôt emploi, et le service Dépôt les injecte à l'exécution (ADR 0001). Les tests, la CI et la démo utilisent un persona inventé (CV, Attentes, Fiches projet, Lettres piégées et Offres synthétiques), et les fixtures d'emails d'alerte sont de vrais emails nettoyés par un script, puis relus. Un historique public ne se réécrit pas : le contrôle anti-fuite doit donc exister dès le premier commit de code.

## Considered Options

- **Privé jusqu'à une v1, puis public** : rejeté. Il faudrait auditer tout l'historique avant la bascule, ou l'écraser, et le processus de conception visible fait partie du showcase.
- **Prompts contenant le Profil en dur** : rejeté. Chaque modification du Profil deviendrait un risque de fuite et un commit du dépôt public.

## Consequences

- **Contrôle anti-fuite en couches** :
  - un hook pre-commit local génère depuis le Dépôt emploi une liste interdite (identité et coordonnées de l'utilisateur, entreprises de ses Candidatures, noms de recruteurs) et bloque tout commit qui en contient une ; la liste elle-même n'est jamais commitée ;
  - gitleaks tourne en pre-commit et en CI pour les secrets ;
  - en CI, un test de `tests/fixtures/` refuse les motifs génériques : email hors allowlist, numéro de téléphone, paramètre d'URL de type jeton ;
  - les documents écrits à partir de données réelles (post-mortems, rapports mensuels, journal des Régressions) sont relus par l'utilisateur avant le commit.
- **Captures** : les captures, GIFs et vidéos se font uniquement sur une instance en `AUTH_MODE=demo`. Seule exception : la capture du dashboard Grafana, que `/metrics` garde sans nom d'entreprise.
- **Démo** : une instance locale (`docker compose -f compose.demo.yml up`), sans instance publique. Les réponses LLM sont rejouées depuis des cassettes enregistrées sur le persona (`make demo-record`), donc sans aucune clé ; un cache miss produit une erreur explicite. Un visiteur peut passer en live avec sa propre clé OpenRouter.
- **Traces Langfuse** : elles restent sur le tailnet. Seuls des chiffres agrégés sont recopiés dans les documents publics, par exemple les métriques du golden set dans le README.
