# PROTOTYPE : l'« agent », sans navigateur embarqué (il pilote celui de Neko par CDP).
FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/* \
 && pip install -q --root-user-action=ignore playwright==1.65.2
ENTRYPOINT ["python", "/app/remplir.py"]
