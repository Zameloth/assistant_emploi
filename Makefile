# Campagne d'évaluation du matching (#9, #69). Coûte de vrais appels LLM : lancée à la main, à
# chaque changement de prompt ou de modèle, jamais par la CI.
#
# Elle tourne dans le conteneur `worker` (aspire ou local), seul à joindre le service Dépôt
# (`DEPOT_API_URL`) et Langfuse. Après un changement de code : `docker compose build worker`
# puis `docker compose up -d worker`. Les arguments de la commande se passent par ARGS.
#
#   make eval                                         une passe, réglages du worker
#   make eval ARGS="--sans-langfuse"
#   make eval-bake-off                                modèles x effort, 3 répétitions
#   make eval-bake-off ARGS="--modeles-adequation openai/gpt-6-luna,deepseek/deepseek-v4.1-flash-1017@deepinfra --efforts low,high --repetitions 5"
#   make eval-bake-off ARGS="--modeles-pre-tri anthropic/claude-haiku-5.5,deepseek/deepseek-v4.1-flash-1017@deepinfra --efforts-pre-tri low,medium,high --efforts-adequation high"
#   (--efforts seul : un effort commun aux deux passes ; --efforts-pre-tri et --efforts-adequation se croisent)
#   (modele@hebergeur impose un hébergeur OpenRouter, sans repli)
#   make eval-redaction                               Passe de vérification sur les Lettres piégées (#70)
#   make eval-redaction ARGS="--nom essai --sans-langfuse"
#   make comparaison ARGS="--ancienne v3 --nouvelle v4"   série de Comparaisons à l'aveugle (#71)
#   make comparaison ARGS="--modele-nouvelle anthropic/claude-opus-5.6 --offres 10"
#   make g-eval-calibrer                              accord du juge G-Eval avec les Comparaisons (#72)
#   make g-eval-pre-filtrer ARGS="--ancienne v3 --nouvelle v4"   refusé sous 80 % d'accord
#   (--modele-juge et --effort-juge, aux deux commandes : un juge se calibre avec ses réglages)

COMPOSE ?= docker compose
ARGS ?=
EVAL = $(COMPOSE) exec -e LLM_MODE=reel worker python -m assistant_emploi.evaluation.campagne_matching
EVAL_REDACTION = $(COMPOSE) exec -e LLM_MODE=reel worker python -m assistant_emploi.evaluation.campagne_redaction
COMPARAISON = $(COMPOSE) exec -e LLM_MODE=reel worker python -m assistant_emploi.evaluation.comparaison
G_EVAL = $(COMPOSE) exec -e LLM_MODE=reel worker python -m assistant_emploi.evaluation.g_eval

.PHONY: eval eval-bake-off eval-redaction comparaison g-eval-calibrer g-eval-pre-filtrer test-eval release-extension

eval:
	$(EVAL) $(ARGS)

eval-bake-off:
	$(EVAL) --bake-off $(ARGS)

eval-redaction:
	$(EVAL_REDACTION) $(ARGS)

comparaison:
	$(COMPARAISON) $(ARGS)

g-eval-calibrer:
	$(G_EVAL) calibrer $(ARGS)

g-eval-pre-filtrer:
	$(G_EVAL) pre-filtrer $(ARGS)

# La partie déterministe de la campagne, celle de la CI : golden set synthétique, cassettes.
test-eval:
	uv run pytest tests/test_evaluation_metriques.py tests/test_evaluation_campagne.py \
		tests/test_evaluation_langfuse_campagne.py tests/test_evaluation_campagne_matching.py \
		tests/test_evaluation_metriques_redaction.py tests/test_evaluation_campagne_redaction.py

# Publie une version de l'extension navigateur (extension/README.md) : vérifie, monte la version,
# committe, tague et POUSSE ; la CI signe et crée la release.
#
#   make release-extension VERSION=0.4.0
release-extension:
	extension/scripts/release.sh "$(VERSION)"
