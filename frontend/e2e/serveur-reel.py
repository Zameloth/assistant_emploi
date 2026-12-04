"""Sert l'app web contre le vrai backend, pour l'e2e « réel » : le Dépôt emploi est le persona
dans un dépôt git temporaire, la base un SQLite monté par les migrations, la SPA le build de
`frontend/dist`. Une Candidature envoyée et sa suggestion « sans réponse » sont déjà là, ainsi
que trois Offres évaluées (entreprises fictives) dans la pile de Tri.

Usage : `python serveur-reel.py <dossier de travail> <port>` ; le Dépôt est lu par le test dans
`<dossier de travail>/depot/clone`.
"""

import datetime as dt
import os
import shutil
import sys
from pathlib import Path

import uvicorn
from alembic import command
from alembic.config import Config
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

RACINE = Path(__file__).resolve().parents[2]
travail, port = Path(sys.argv[1]).resolve(), int(sys.argv[2])
shutil.rmtree(travail, ignore_errors=True)
travail.mkdir(parents=True)
url = f"sqlite:///{travail / 'base.db'}"
os.environ["DATABASE_URL"] = url
os.environ["AUTH_MODE"] = "dev"

from assistant_emploi.adequation.factice import evaluer_offre_fictive  # noqa: E402  (après l'env.)
from assistant_emploi.config import Settings  # noqa: E402
from assistant_emploi.depot.factice import depot_factice  # noqa: E402
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie  # noqa: E402
from assistant_emploi.depot.port import NouvelleCandidature, Transition  # noqa: E402
from assistant_emploi.horloge import HorlogeReelle  # noqa: E402
from assistant_emploi.suivi.cache import mettre_a_jour_cache  # noqa: E402
from assistant_emploi.suivi.models import SuggestionEnBase  # noqa: E402
from assistant_emploi.web.app import create_app  # noqa: E402

command.upgrade(Config(str(RACINE / "alembic.ini")), "head")
engine = create_engine(url)
depot = depot_factice(RACINE / "tests" / "fixtures" / "persona", travail / "depot")
horloge = HorlogeReelle()
dossier = depot.creer_candidature(
    NouvelleCandidature(
        offre=OffreSuivie(
            intitule="Data Analyst",
            entreprise="Brumeval",
            url="https://example.com/brumeval/1",
            source="LinkedIn",
        ),
        date=dt.date(2026, 11, 1),
    )
)
depot.appliquer_transition(dossier, Transition(vers="prete", date=dt.date(2026, 11, 2)))
depot.appliquer_transition(
    dossier,
    Transition(
        vers="envoyee",
        date=dt.date(2026, 11, 2),
        envoi=Envoi(date=dt.date(2026, 11, 2), source="LinkedIn"),
    ),
)
# Une seconde Candidature, que les e2e de l'onglet Candidatures lisent sans que ceux de
# « À confirmer » (qui consomment la Suggestion de la première) la changent.
cobaltix = depot.creer_candidature(
    NouvelleCandidature(
        offre=OffreSuivie(
            intitule="Ingénieur Données",
            entreprise="Cobaltix",
            url="https://example.com/cobaltix/1",
            source="LinkedIn",
        ),
        date=dt.date(2026, 11, 5),
    )
)
depot.ajouter_evenement(
    cobaltix, Evenement(date=dt.date(2026, 11, 6), type="note", note="Annonce relue avec soin")
)
mettre_a_jour_cache(depot, engine)
with Session(engine) as session, session.begin():
    session.add(
        SuggestionEnBase(
            dossier=dossier, type="sans_reponse", statut="en_attente", creee_le=horloge.maintenant()
        )
    )


with Session(engine) as session, session.begin():
    evaluer_offre_fictive(session, "Pixelia", score=86.0, alerte=True)
    evaluer_offre_fictive(
        session,
        "Cobaltix",
        verdict="postuler_sous_condition",
        score=70.0,
        condition="que le poste soit en CDI",
    )
    evaluer_offre_fictive(session, "Ondalis", score=64.0)

app = create_app(
    job_queue=App(connector=InMemoryConnector()),
    settings=Settings(
        _env_file=None,
        auth_mode="dev",
        database_url=url,
        frontend_dist=RACINE / "frontend" / "dist",
    ),
    depot=depot,
    horloge=horloge,
)
uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
