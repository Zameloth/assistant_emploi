# Modèles et briques d'agent

> Recherche pour l'issue #4. Faits vérifiés le **2026-12-01** sur sources primaires (catalogue OpenRouter via `GET https://openrouter.ai/api/v1/models`, documentations officielles). Les prix bougent souvent : relancer la requête du catalogue avant de figer un choix.

## TL;DR — recommandation

- **Triage d'Adéquation** : un modèle « petit » à ~0,10 $/M en entrée et ~0,50 $/M en sortie (**Claude Haiku 5.5**, **GPT-6 Luna**, ou **DeepSeek V4.1 Flash** encore moins cher), avec le Profil et les Attentes en préfixe mis en cache. Ordre de grandeur : **5 à 10 $/mois** pour 200 Offres/jour.
- **Avis détaillé et rédaction en français** (lettre, Variante CV) : un modèle milieu de gamme fort, **Claude Sonnet 5.5** ou **GPT-6.2 Sol** (2 $/M en entrée, 10 $/M en sortie), et **Claude Opus 5.5** (4 $/20 $) en option pour les lettres. Ordre de grandeur : **5 à 20 $/mois**.
- **Budget total réaliste : 20 à 40 $/mois**, avec un plafond prudent à 100 $. Il faut ajouter les frais OpenRouter de 5,5 % sur l'achat de crédits.
- **Framework : PydanticAI.** Il a un support natif d'OpenRouter, des sorties typées (une Adéquation critère par critère se modélise bien en Pydantic), un client MCP et une instrumentation OpenTelemetry vers Langfuse. Une boucle faite maison reste une bonne alternative si le but est de montrer la boucle elle-même.
- **Serveur MCP sur le Dépôt emploi : oui, mais étroit.** Lecture par défaut, écriture limitée à des brouillons, chemin verrouillé. Ne pas réutiliser tel quel `mcp-server-git` en écriture.
- **Évaluation : Langfuse self-hosted** (déjà maîtrisé : traces, datasets, expériences, LLM-as-a-judge, tout en MIT) **+ des tests pytest/DeepEval** en CI. Le choix des modèles doit lui-même sortir d'une évaluation (bake-off sur un jeu d'Offres étiquetées par Théo) : c'est le cœur du showcase.

---

## 1. Modèles disponibles sur OpenRouter (prix au 2026-12-01)

Source : `https://openrouter.ai/api/v1/models` (champ `pricing`, converti en $ par million de tokens). Tous les modèles listés ci-dessous déclarent `tools`, `structured_outputs` et `response_format` dans `supported_parameters`.

### 1.1 Petits modèles (triage à fort volume)

| Modèle (slug OpenRouter) | Entrée $/M | Sortie $/M | Lecture cache $/M | Écriture cache $/M | Contexte | Sortie |
|---|---|---|---|---|---|---|
| `anthropic/claude-haiku-5.5` | 0,10 | 0,50 | 0,01 | 0,125 (5 min) / 0,20 (1 h) | 1M | 2026-10-07 |
| `openai/gpt-6-luna` | 0,10 | 0,50 | 0,01 | 0,125 | 1,05M | 2026-09-22 |
| `deepseek/deepseek-v4.1-flash` | 0,051 | 0,567 | 0,018 | — | 1M | 2026-09-10 |
| `deepseek/deepseek-v4.1-flash-1017` | 0,02 | 0,20 | 0,001 | — | 1M | 2026-10-17 |
| `qwen/qwen3.8-flash` | 0,15 | 0,47 | 0,016 | — | 1M | 2026-08-26 |
| `z-ai/glm-5.3-flash` | 0,036 | 0,082 | 0,03 | — | 1M | 2026-08-26 |
| `mistralai/mistral-small-2603` | 0,15 | 0,60 | — | — | 262k | 2026-03-16 |
| `google/gemini-3.5-flash-lite` | 0,30 | 2,50 | 0,03 | 0,083 | 1M | 2026-07-21 |
| `google/gemini-3.8-flash` | 0,825 | 4,125 | 0,083 | 0,042 | 1M | 2026-09-02 |

Remarques :
- Claude Haiku 5.5 a un palier tarifaire au-delà de 100k tokens de prompt (×5). Ce palier ne concerne pas ce projet, car les prompts restent bien en dessous. GPT-6 Luna a un palier au-delà de 272k tokens.
- Chez Google, même les « Flash » coûtent désormais nettement plus cher en sortie que Haiku ou Luna. Le tarif de sortie s'applique aussi au raisonnement interne (`internal_reasoning`).
- Pour un usage en français, Mistral reste une option crédible et européenne. `mistralai/mistral-large-4-0` (0,70 $/2,10 $, sorti le 2026-10-06) est intéressant pour le prix, mais aucun benchmark indépendant n'a été vérifié ici.

### 1.2 Modèles forts (avis détaillé et rédaction)

| Modèle | Entrée $/M | Sortie $/M | Lecture cache $/M | Écriture cache $/M | Sortie |
|---|---|---|---|---|---|
| `anthropic/claude-sonnet-5.5` | 2 | 10 | 0,10 | 2,50 (5 min) / 4 (1 h) | 2026-09-28 |
| `anthropic/claude-opus-5.5` | 4 | 20 | 0,20 | 5 / 8 | 2026-09-22 |
| `anthropic/claude-fable-5.2` (haut de gamme) | 8 | 40 | 0,20 | 10 | 2026-11-09 |
| `openai/gpt-6.1-terra` | 1 | 5 | 0,05 | 1,25 | 2026-10-26 |
| `openai/gpt-6.2-sol` | 2 | 10 | 0,10 | 2,50 | 2026-11-17 |
| `openai/gpt-6.2-astra` (haut de gamme) | 8 | 40 | 0,40 | 10 | 2026-11-17 |
| `google/gemini-4-hydrogen` | 1,5 | 7,5 | 0,075 | 0,083 | 2026-11-12 |
| `google/gemini-4-argon` / `gemini-4-carbon` | 4 | 20 | 0,20 | 0,375 | oct.–nov. 2026 |
| `mistralai/mistral-large-4-0` | 0,70 | 2,10 | 0,07 | — | 2026-10-06 |
| `qwen/qwen4-max` | 1,425 | 4,275 | 0,071 | 1,78 | 2026-11-16 |
| `deepseek/deepseek-v4-pro-0813` | 0,111 | 4,30 | 0,097 | — | 2026-08-12 |
| `moonshotai/kimi-k3.1-pro` | 0,253 | 8,80 | 0,18 | — | 2026-10-23 |

Pour la rédaction en français sans invention de faits, le critère décisif n'est pas le prix, qui reste faible au volume visé. Le critère décisif est la **fidélité aux fiches projets** et la **qualité stylistique en français**. Ces deux points se mesurent (voir §5) au lieu de se deviner : aucun classement public ne couvre la tâche « lettre de motivation en français, ancrée sur des fiches ».

### 1.3 Batch API (−50 %)

OpenRouter propose une Batch API (variantes `:batch` visibles dans le catalogue, par exemple `anthropic/claude-sonnet-5.5:batch` à 1 $/5 $). D'après [la doc](https://openrouter.ai/docs/guides/features/batch-api) :
- le prix est « typically 50% of the sync per-token price » ;
- les résultats arrivent « within 24 hours on most providers », souvent en quelques minutes ;
- les requêtes sont envoyées en JSON inline (pas d'upload JSONL), avec un `custom_id` par requête ;
- la sortie est en texte seulement ;
- **la ZDR n'est pas compatible** : « Batch keeps data for 30 days, so it cannot run when your privacy settings require ZDR ».

Usage pertinent : le **scoring nocturne** des Offres collectées dans la journée, avant le Digest, ainsi que les **campagnes d'évaluation**. Le batch ne convient pas à l'Alerte immédiate. Attention à la rétention de 30 jours pour des données personnelles (CV, Profil).

## 2. Prompt caching via OpenRouter

Source : [OpenRouter — Prompt caching](https://openrouter.ai/docs/features/prompt-caching).

| Fournisseur | Mode | Minimum | TTL | Écriture | Lecture |
|---|---|---|---|---|---|
| OpenAI | Automatique (explicite possible sur GPT-5.6+) | 1 024 tokens | 30 min (12 h en explicite) | 1,25× sur GPT-5.6+ | 0,25× ou 0,5× |
| Anthropic | `cache_control` au niveau racine (automatique) ou par bloc (explicite) | 512 à 4 096 selon le modèle | 5 min (1 h en option) | 1,25× (5 min), 2× (1 h) | 0,1× |
| Google Gemini | Implicite et `cache_control` explicite | 1 024 (Flash) | ~3-5 min | Entrée + stockage | 0,25× |
| DeepSeek | Automatique | — | — | 1× | 0,1× |
| Qwen (Alibaba) | Explicite uniquement | — | 5 min | 1,25× | 0,1× |

Points utiles :
- OpenRouter fait du **sticky routing** : il renvoie les requêtes suivantes vers le même fournisseur pour garder le cache chaud.
- Il y a au maximum 4 breakpoints explicites chez Anthropic.
- L'usage du cache se vérifie dans `prompt_tokens_details.cached_tokens` et `cache_write_tokens`, et via `cache_discount`.
- Pour le scoring, l'ordre du prompt doit être **[consignes + grille de critères + Profil + Attentes] → [Offre]**. Le préfixe stable (plusieurs milliers de tokens) passe au-dessus des seuils minimaux et est relu à 0,1× pendant toute une passe de scoring.
- PydanticAI traduit ses marqueurs `CachePoint` en `cache_control` pour Anthropic et Gemini seulement ([doc PydanticAI/OpenRouter](https://pydantic.dev/docs/ai/models/openrouter/)). Chez OpenAI et DeepSeek, le cache est automatique.

## 3. Estimation du budget mensuel

Hypothèses, à corriger avec les vraies traces Langfuse :
- 200 Offres par jour en haut de fourchette, soit **6 000 Offres par mois** ;
- par Offre : un préfixe caché de ~6k tokens, ~1,5k tokens d'Offre et ~1,8k tokens de sortie (raisonnement par critère en JSON, raisonnement interne compris) ;
- ~10 % des Offres (600 par mois) repassent sur un modèle fort pour un avis détaillé ;
- ~30 Dossiers de candidature par mois, chacun avec une boucle d'agent d'environ 3 tours à ~15k tokens de contexte et ~3k tokens de sortie par tour.

| Poste | Modèle | Calcul approximatif | $/mois |
|---|---|---|---|
| Triage de toutes les Offres | Claude Haiku 5.5 / GPT-6 Luna (cache) | 6k×0,01 + 1,5k×0,10 + 1,8k×0,50 ≈ 0,0011 $/Offre | **≈ 7** |
| Variante moins chère | DeepSeek V4.1 Flash | ≈ 0,0012 $/Offre | ≈ 7 |
| Variante Gemini | Gemini 3.5 Flash Lite | ≈ 0,005 $/Offre | ≈ 31 |
| Avis détaillé (10 %) | Claude Sonnet 5.5 / GPT-6.2 Sol | ≈ 0,022 $/Offre × 600 | **≈ 13** (≈ 6,5 en batch) |
| Scoring de tout en modèle fort (référence) | Sonnet 5.5 | 0,022 × 6 000 | ≈ 130 (≈ 65 en batch) |
| Dossiers de candidature | Sonnet 5.5 | ≈ 0,2 $/dossier × 30 | **≈ 6** |
| Variante lettres | Opus 5.5 | ≈ 0,4 $/dossier × 30 | ≈ 12 |
| Campagnes d'évaluation (LLM-as-judge, bake-offs) | variable | quelques runs de 100 cas | 5 à 20 |

**Total : environ 20 à 40 $/mois** pour l'architecture en deux étages. Le plafond de 100 $ n'est atteint que si l'on score tout avec un modèle fort. Il faut ajouter la commission OpenRouter : « 5.5% ($0.80 minimum) fee when you purchase credits », sans majoration sur l'inférence ([FAQ](https://openrouter.ai/docs/faq)). Recommandation : fixer une limite de crédit sur la clé API.

Confidentialité : OpenRouter ne journalise pas les prompts sauf opt-in, et permet d'exiger la **ZDR** chez les fournisseurs ([FAQ](https://openrouter.ai/docs/faq)). Pour le Profil et les CV, activer « ZDR only » est cohérent. Cela exclut la Batch API (rétention de 30 jours), donc il faut arbitrer.

## 4. Framework d'agent

Critères : (a) lisibilité du code pour un recruteur qui lit le dépôt ; (b) adéquation avec OpenRouter, c'est-à-dire multi-modèles via un seul endpoint ; (c) intégration de l'évaluation et de l'observabilité ; (d) démonstration que Théo maîtrise la boucle.

| Option | OpenRouter | Lisibilité / showcase | Observabilité | Verdict |
|---|---|---|---|---|
| **Boucle faite maison** (SDK `openai` pointé sur `https://openrouter.ai/api/v1`) | Natif (API compatible OpenAI) | Excellente : ~150 lignes qui montrent tool calls, arrêt et budget de tours. Mais il faut réécrire validation, retries et streaming | SDK Langfuse (`@observe`) à câbler à la main | Très bon signal « je comprends la boucle », plus de code à maintenir |
| **PydanticAI** | **Natif** : `OpenRouterModel`, `OpenRouterProvider`, `OpenRouterModelSettings` (raisonnement, cache, routage de fournisseurs) ; `pip install "pydantic-ai-slim[openrouter]"` ([doc](https://pydantic.dev/docs/ai/models/openrouter/)) | Bonne : du Python typé, `output_type` = modèle Pydantic, outils = fonctions décorées, dépendances injectées. Peu de magie | OpenTelemetry → Langfuse via `Agent.instrument_all()` ([doc Langfuse](https://langfuse.com/integrations/frameworks/pydantic-ai)) ; client MCP intégré | **Recommandé** |
| **OpenAI Agents SDK** | Possible via `OpenAIChatCompletionsModel` + `AsyncOpenAI(base_url=...)`, mais il utilise par défaut la Responses API, que « many other LLM providers still do not support » ; le tracing est envoyé chez OpenAI par défaut (`set_tracing_disabled(True)` nécessaire) ([doc](https://openai.github.io/openai-agents-python/models/)) | Bonne | Il faut un processeur de traces tiers | Correct, mais tourné vers OpenAI |
| **Claude Agent SDK** | Possible via `ANTHROPIC_BASE_URL=https://openrouter.ai/api` ([doc OpenRouter](https://openrouter.ai/docs/guides/community/anthropic-agent-sdk)) | Il « runs the Claude Code binary » ([doc Anthropic](https://code.claude.com/docs/en/agent-sdk/overview)) : outils intégrés de code (fichiers, shell), permissions, sessions. Très puissant, mais c'est l'agent d'Anthropic, pas celui de Théo | Hooks | Inadapté à l'objectif « construire son agent » et au multi-modèles |
| **LangGraph** | `langchain-openrouter` / `ChatOpenRouter` ([doc](https://docs.langchain.com/oss/python/integrations/chat/openrouter)) | Graphe d'états explicite et durable, mais pile LangChain verbeuse et plus d'indirections | LangSmith par défaut, Langfuse via callback | Surdimensionné pour ce besoin |

**Recommandation.** Utiliser **PydanticAI** pour l'agent et le scoring :
- le scoring d'Adéquation n'est pas agentique : c'est un appel à sortie structurée (`output_type=Adequation`, avec une liste de critères, un verdict et des justifications), que PydanticAI rend très lisible ;
- la rédaction est agentique : outils `lire_fiche_projet`, `lister_projets`, `lire_variante_cv`, etc., éventuellement exposés par le serveur MCP ;
- `agent.iter()` expose les nœuds de la boucle, ce qui montre la boucle sans la réécrire.

Si Théo veut un signal fort de « boucle maison », il peut écrire **une** boucle de tool use minimale à la main pour l'agent de rédaction, à côté de PydanticAI pour le scoring. Cette option est à trancher dans un ADR.

## 5. Serveur MCP exposant le Dépôt emploi

État de MCP : la spécification courante est la révision **2026-07-28** ([spec](https://modelcontextprotocol.io/specification/latest)). Elle définit les primitives serveur *Resources*, *Prompts* et *Tools*, ainsi que des extensions optionnelles (Tasks, Skills over MCP, MCP Apps). Elle pose explicitement : « Tools represent arbitrary code execution and must be treated with appropriate caution » et « Hosts must obtain explicit user consent before invoking any tool ».

**Est-ce une bonne conception ? Oui, avec trois conditions.**

1. **Intérêt réel.**
   - Le Dépôt emploi est la source de vérité du Profil. L'exposer via MCP le rend utilisable par l'agent maison, mais aussi par Claude Code ou n'importe quel client MCP, sans dupliquer de logique.
   - Les fiches projets peuvent devenir des *Resources* et la lettre type un *Prompt*.
   - C'est aussi une brique de showcase lisible et réutilisable.
2. **Périmètre étroit et orienté métier.**
   - Préférer des outils métier (`lister_projets`, `lire_fiche_projet(id)`, `lire_variante_cv(nom)`, `lister_candidatures`, `ecrire_brouillon(candidature, fichier, contenu)`) à un accès git générique.
   - Le serveur de référence [`mcp-server-git`](https://github.com/modelcontextprotocol/servers/tree/main/src/git) se déclare « early-stage ». Il offre `git_commit`, `git_checkout` et `git_merge`. Sans `--repository`, il « reads and writes any Git repository the server process can reach ». Il est utilisable en lecture avec `--repository` verrouillé, mais pas comme interface d'écriture de l'agent.
3. **Écriture sous validation.**
   - Cela découle directement du glossaire (« sous la validation de Théo à chaque étape »). L'agent écrit des brouillons dans une branche ou un dossier dédié, et Théo relit le diff avant de fusionner.
   - Transport **stdio** en local, ou HTTP lié à 127.0.0.1 sur le homelab.

**Anti-hallucination.** Faire renvoyer par les outils des fiches avec des identifiants stables et exiger que chaque affirmation factuelle de la lettre cite son `fiche_id`. Cela rend l'ancrage **vérifiable automatiquement** en évaluation (§6).

## 6. Évaluation et observabilité

| Outil | Ce qu'il apporte | Points d'attention |
|---|---|---|
| **Langfuse self-hosted** (déjà utilisé) | Traces, coûts, datasets, expériences via SDK, LLM-as-a-judge, annotation queues, playground. Tout est sous MIT depuis juin 2025 ([annonce](https://langfuse.com/blog/2025-06-04-open-sourcing-langfuse-product)) ; seules des fonctions de gouvernance (SCIM, audit logs, RBAC par projet, protected labels) sont réservées à l'édition Enterprise ([licence](https://langfuse.com/self-hosting/license-key)) | Socle naturel. OpenRouter *Broadcast* sait envoyer les traces vers Langfuse, mais la doc ne dit pas si une URL self-hosted est acceptée ([doc](https://openrouter.ai/docs/guides/features/broadcast/overview)) ; l'instrumentation OTel côté PydanticAI suffit |
| **DeepEval** | Métriques prêtes à l'emploi : *Faithfulness* (« factually consistent with the provided context »), *G-Eval* (critères libres en langage naturel), intégration pytest (`deepeval test run`) ; n'importe quel juge via LiteLLM ou `DeepEvalBaseLLM` ([doc](https://deepeval.com/docs/metrics-introduction)) | Confident AI (cloud) est optionnel. Avec un juge non OpenAI, « we CANNOT guarantee that evaluations will work as expected » |
| **Inspect** (UK AISI) | Framework d'évaluation rigoureux : Task = dataset + solver + scorer, agent `react()`, visualiseur `inspect view`, accès à OpenRouter ([doc](https://inspect.aisi.org.uk/providers.html)) | Très crédible, mais orienté évaluation de modèles et sécurité ; deuxième écosystème à apprendre |
| **promptfoo** | Matrices YAML prompts × modèles, red-teaming | OpenAI a annoncé son rachat le 2026-03-09 tout en promettant de garder le projet open source ([annonce](https://openai.com/index/openai-to-acquire-promptfoo/)). Outil orienté Node/YAML, moins aligné avec un projet Python |

**Recommandation : Langfuse + pytest/DeepEval, et rien de plus au départ.**
- **Jeu doré d'Adéquation** : 50 à 100 Offres réelles (FR et EN), étiquetées par Théo (postuler oui/non, plus une note par critère), stockées comme dataset Langfuse.
  - Métriques : accord sur la décision (précision et rappel sur « postuler »), écart par critère, coût et latence par Offre.
  - Le **bake-off des modèles de triage** (Haiku 5.5, GPT-6 Luna, DeepSeek V4.1 Flash, Mistral Small) se lance comme une expérience Langfuse : le choix du modèle devient un résultat mesuré et publiable dans le README.
- **Rédaction** :
  - test déterministe : chaque affirmation de la lettre cite un `fiche_id` existant ;
  - juge LLM *Faithfulness* (DeepEval) contre les fiches citées ;
  - G-Eval pour le ton et le français ;
  - utiliser comme juge un modèle d'une **autre famille** que le rédacteur.
- **Retours humains** : les décisions de Théo (garder ou rejeter une Offre, corrections de lettre) remontent comme scores Langfuse et alimentent le jeu doré.

## Sources

- Catalogue OpenRouter (prix, paramètres) : `https://openrouter.ai/api/v1/models`, interrogé le 2026-12-01
- OpenRouter — Prompt caching : https://openrouter.ai/docs/features/prompt-caching
- OpenRouter — Batch API : https://openrouter.ai/docs/guides/features/batch-api
- OpenRouter — FAQ (frais, ZDR) : https://openrouter.ai/docs/faq
- OpenRouter — Broadcast : https://openrouter.ai/docs/guides/features/broadcast/overview
- OpenRouter — Claude Agent SDK : https://openrouter.ai/docs/guides/community/anthropic-agent-sdk
- PydanticAI — OpenRouter : https://pydantic.dev/docs/ai/models/openrouter/
- OpenAI Agents SDK — Models : https://openai.github.io/openai-agents-python/models/
- Claude Agent SDK — Overview : https://code.claude.com/docs/en/agent-sdk/overview
- LangChain — ChatOpenRouter : https://docs.langchain.com/oss/python/integrations/chat/openrouter
- MCP — Spécification : https://modelcontextprotocol.io/specification/latest
- MCP — mcp-server-git : https://github.com/modelcontextprotocol/servers/tree/main/src/git
- Langfuse — Évaluation : https://langfuse.com/docs/evaluation/overview ; open-sourcing : https://langfuse.com/blog/2025-06-04-open-sourcing-langfuse-product ; licence : https://langfuse.com/self-hosting/license-key ; PydanticAI : https://langfuse.com/integrations/frameworks/pydantic-ai
- DeepEval — Metrics : https://deepeval.com/docs/metrics-introduction
- Inspect : https://inspect.aisi.org.uk/ ; providers : https://inspect.aisi.org.uk/providers.html
- OpenAI — rachat de promptfoo : https://openai.com/index/openai-to-acquire-promptfoo/

## Non vérifié / à confirmer

- La qualité comparée des modèles en français et en fidélité aux sources : aucun benchmark primaire pertinent. À trancher par le bake-off du §6.
- Les volumes de tokens par Offre et par dossier sont des hypothèses. À recaler sur les premières traces.
- Le support d'une URL Langfuse self-hosted par OpenRouter Broadcast.
- La finalisation du rachat de promptfoo et sa licence actuelle.
