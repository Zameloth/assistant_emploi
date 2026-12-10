# Campagne d'évaluation du matching (#9, #69). Coûte de vrais appels LLM : lancée à la main, à
# chaque changement de prompt ou de modèle, jamais par la CI.
#
# Elle tourne dans le conteneur `worker` (aspire ou local), seul à joindre le service Dépôt
# (`DEPOT_API_URL`) et Langfuse. Après un changement de code : `docker compose build worker`
# puis `docker compose up -d worker`. Les arguments de la commande se passent par ARGS.
#
#   make eval                                         une passe, réglages du worker
#   make eval ARGS="--sans-langfuse"
#   make eval-bake-off                                modèle de triage x effort, 3 répétitions
#   make eval-bake-off ARGS="--modeles anthropic/claude-haiku-5.5 --efforts low,high --repetitions 5"

COMPOSE ?= docker compose
ARGS ?=
EVAL = $(COMPOSE) exec -e LLM_MODE=reel worker python -m assistant_emploi.evaluation.eval_matching

.PHONY: eval eval-bake-off test-eval

eval:
	$(EVAL) $(ARGS)

eval-bake-off:
	$(EVAL) --bake-off $(ARGS)

# La partie déterministe de la campagne, celle de la CI : golden set synthétique, cassettes.
test-eval:
	uv run pytest tests/test_evaluation_metriques.py tests/test_evaluation_campagne.py \
		tests/test_evaluation_experience_langfuse.py tests/test_evaluation_commande.py
