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

from assistant_emploi.adequation.models import Adequation  # noqa: E402  (après l'environnement)
from assistant_emploi.collecte.service import enregistrer_offre  # noqa: E402
from assistant_emploi.config import Settings  # noqa: E402
from assistant_emploi.depot.factice import depot_factice  # noqa: E402
from assistant_emploi.depot.fichiers import Envoi, OffreSuivie  # noqa: E402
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
mettre_a_jour_cache(depot, engine)
with Session(engine) as session, session.begin():
    session.add(
        SuggestionEnBase(
            dossier=dossier, type="sans_reponse", statut="en_attente", creee_le=horloge.maintenant()
        )
    )


def evaluer(session: Session, entreprise: str, verdict: str, score: float, alerte: bool) -> None:
    """Une Offre fictive et son Adéquation complète, pour la pile de Tri."""
    offre = enregistrer_offre(
        session,
        source="Welcome to the Jungle",
        entreprise=entreprise,
        titre="Ingénieur data",
        ville="Paris",
        url=f"https://example.com/{entreprise.lower()}/1",
        texte=f"{entreprise} cherche un ingénieur data. Python, SQL, CDI.",
        vue_le=horloge.maintenant(),
    ).offre
    session.add(
        Adequation(
            offre_id=offre.id,
            evaluee_le=horloge.maintenant(),
            etape="terminee",
            version_prompt_pre_tri="pre_tri.v1",
            modele_pre_tri="factice",
            estimation=70,
            champs={"titre": "Ingénieur data", "contrat": "cdi"},
            eliminations=[],
            version_prompt="adequation_complete.v1",
            modele="factice",
            texte_complet=True,
            langue="fr",
            criteres=[
                {
                    "critere": "stack",
                    "appreciation": "colle",
                    "justification": "Python et SQL au quotidien.",
                    "citations_offre": ["Python, SQL"],
                }
            ],
            verdict=verdict,
            condition="que le poste soit en CDI" if verdict == "postuler_sous_condition" else None,
            synthese=f"Un poste de data chez {entreprise}.",
            score=score,
            drapeau_incoherence=False,
            citations_introuvables=[],
            alerte_immediate=alerte,
        )
    )


with Session(engine) as session, session.begin():
    evaluer(session, "Pixelia", "postuler", 86.0, alerte=True)
    evaluer(session, "Cobaltix", "postuler_sous_condition", 70.0, alerte=False)
    evaluer(session, "Ondalis", "postuler", 64.0, alerte=False)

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
