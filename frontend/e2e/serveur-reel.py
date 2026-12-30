"""Sert l'app web contre le vrai backend, pour l'e2e « réel » : le Dépôt emploi est le persona dans
un dépôt git temporaire, la base un SQLite monté par les migrations, la SPA le build de
`frontend/dist`. Une Candidature envoyée et sa suggestion « sans réponse » sont déjà là, une
Candidature en préparation au Dossier prêt à relire, avec une Réponse générée à une Question de
son formulaire, une Candidature « prête » à soumettre depuis la vue Envoi, trois Offres évaluées
(entreprises fictives) dans la pile de Tri, une Offre d'alerte tirée au sort pour l'aveugle
(Verdalia, Verdict « passer »), une Offre `tirage` déjà évaluée (Zephyrine, Verdict « passer »),
deux Offres à labelliser (les `annonce.md` des
Candidatures du persona) dans l'onglet Labels, et deux autres, labellisées il y a trois
semaines, pour son mode cohérence, et une série de deux Comparaisons à l'aveugle.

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
from assistant_emploi.collecte.service import enregistrer_offre  # noqa: E402
from assistant_emploi.config import Settings  # noqa: E402
from assistant_emploi.depot.factice import depot_factice  # noqa: E402
from assistant_emploi.depot.fichiers import Envoi, Evenement, OffreSuivie  # noqa: E402
from assistant_emploi.depot.port import NouvelleCandidature, Transition  # noqa: E402
from assistant_emploi.evaluation.golden_set import (  # noqa: E402
    ajouter_a_labelliser,
    importer_annonces,
    labelliser,
)
from assistant_emploi.evaluation.models import Comparaison  # noqa: E402
from assistant_emploi.evaluation.tirage import tirer_pour_le_golden_set  # noqa: E402
from assistant_emploi.horloge import HorlogeReelle, HorlogeReglable  # noqa: E402
from assistant_emploi.redaction.dossier import empreinte_des_brouillons  # noqa: E402
from assistant_emploi.redaction.models import DossierEnBase, QuestionEnBase  # noqa: E402
from assistant_emploi.redaction.rapport import (  # noqa: E402
    Affirmation,
    Check,
    CheckId,
    CheckStatus,
    RapportPasse,
    RapportVerification,
    StatutAffirmation,
)
from assistant_emploi.redaction.verifications import CHECKS_D_UNE_REPONSE  # noqa: E402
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


def pdf_d_une_page(texte: str) -> bytes:
    """Un PDF minimal et valide d'une page, à la place d'une compilation LaTeX (TeX Live n'est
    pas requis par les e2e)."""
    flux = f"BT /F1 18 Tf 72 720 Td ({texte}) Tj ET".encode()
    objets = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(flux) + flux + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    sortie, positions = bytearray(b"%PDF-1.4\n"), []
    for numero, objet in enumerate(objets, start=1):
        positions.append(len(sortie))
        sortie += b"%d 0 obj\n" % numero + objet + b"\nendobj\n"
    xref = len(sortie)
    sortie += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objets) + 1)
    sortie += b"".join(b"%010d 00000 n \n" % p for p in positions)
    sortie += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objets) + 1,
        xref,
    )
    return bytes(sortie)


# Une Candidature « en préparation » dont le Dossier est prêt à relire : brouillons écrits, PDF
# posés comme par une compilation, rapports enregistrés comme par la génération (#60).
orvanne = depot.creer_candidature(
    NouvelleCandidature(
        offre=OffreSuivie(
            intitule="Ingénieur ML",
            entreprise="Orvanne",
            url="https://example.com/orvanne/1",
            source="LinkedIn",
        ),
        date=dt.date(2026, 11, 20),
    )
)
cv = depot.ecrire_variante_cv(
    orvanne,
    langue="fr",
    contenu="fr_content",
    jobtitle="Ingénieure ML junior",
    cvaccroche="Ingénieure ML junior, j'entraîne des modèles, je les évalue sur des jeux "
    "construits à la main et je les livre en production.",
)
lettre = depot.ecrire_lettre(
    orvanne,
    macros={
        "entreprise": "Orvanne",
        "poste": "Ingénieur ML",
        "motivation": "J'ai construit un jeu de 60 questions pour évaluer un assistant.",
    },
)
clone = travail / "depot" / "clone"
(clone / cv).with_suffix(".pdf").write_bytes(pdf_d_une_page("CV Orvanne"))
(clone / lettre).with_suffix(".pdf").write_bytes(pdf_d_une_page("Lettre Orvanne"))
# Une Candidature « prête » : brouillons écrits, PDF posés comme compilés, puis « prête », qui
# copie les PDF dans son dossier ; la vue Envoi la soumet (#63).
velmora = depot.creer_candidature(
    NouvelleCandidature(
        offre=OffreSuivie(
            intitule="Data Scientist",
            entreprise="Velmora",
            url="https://example.com/velmora/1",
            source="LinkedIn",
        ),
        date=dt.date(2026, 11, 25),
    )
)
cv_velmora = depot.ecrire_variante_cv(
    velmora, langue="fr", contenu="fr_content", jobtitle="Data Scientist", cvaccroche="Accroche."
)
lettre_velmora = depot.ecrire_lettre(velmora, macros={"entreprise": "Velmora"})
(clone / cv_velmora).with_suffix(".pdf").write_bytes(pdf_d_une_page("CV Velmora"))
(clone / lettre_velmora).with_suffix(".pdf").write_bytes(pdf_d_une_page("Lettre Velmora"))
depot.marquer_prete(velmora, dt.date(2026, 11, 27))

passe = RapportPasse(
    affirmations=[
        Affirmation(
            id="s1",
            affirmation="je les livre en production",
            statut=StatutAffirmation.NON_ETAYEE,
            motif="Aucune Fiche projet ne parle d'un modèle déployé en production.",
            document="cv",
            macro="cvaccroche",
        ),
        Affirmation(
            id="s2",
            affirmation="une première expérience de Kubernetes",
            statut=StatutAffirmation.INTERDITE,
            motif="Kubernetes est dans la liste « pas d'expérience ».",
            code="terme_interdit",
            document="lettre",
            macro="motivation",
        ),
        Affirmation(
            id="s3",
            affirmation="un jeu de 60 questions",
            fiche_id="assistant_recherche_documentaire",
            passage="un jeu de 60 questions",
            statut=StatutAffirmation.ETAYEE,
            motif="La Fiche projet le dit.",
            document="lettre",
            macro="motivation",
        ),
    ],
    version_prompt="v2",
    modele="modele-de-demo",
)

mettre_a_jour_cache(depot, engine)
with Session(engine) as session, session.begin():
    session.add(
        DossierEnBase(
            dossier=orvanne,
            offre_id=None,  # aucune Offre de plus dans la pile de Tri des autres e2e
            statut="pret_a_relire",
            je_postule_le=horloge.maintenant(),
            pret_a_relire_le=horloge.maintenant(),
            langue="fr",
            variante_cv=cv,
            lettre=lettre,
            reprises=0,
            rapport=RapportVerification(
                checks=[Check(id=CheckId.COMPILATION, status=CheckStatus.OK)]
            ).model_dump(mode="json"),
            passe=passe.model_dump(mode="json"),
            empreinte_passe=empreinte_des_brouillons(depot.brouillons(orvanne)),
            justifications={},
            citations=[],
        )
    )
    # le Dossier de Velmora, généré puis relu : son formulaire (champs, lettre) se lit
    session.add(
        DossierEnBase(
            dossier=velmora,
            offre_id=None,
            statut="pret_a_relire",
            je_postule_le=horloge.maintenant(),
            pret_a_relire_le=horloge.maintenant(),
            langue="fr",
            variante_cv=cv_velmora,
            lettre=lettre_velmora,
            reprises=0,
        )
    )
    session.add(
        SuggestionEnBase(
            dossier=dossier, type="sans_reponse", statut="en_attente", creee_le=horloge.maintenant()
        )
    )

# Une Question de son formulaire, sa Réponse générée et vérifiée comme par le worker (#62).
REPONSE_ORVANNE = (
    "Vos modèles servent des usines : je veux apprendre à les évaluer en conditions réelles, "
    "comme je l'ai fait pour un assistant documentaire."
)
with Session(engine) as session, session.begin():
    session.add(
        QuestionEnBase(
            dossier=orvanne,
            nature="question",
            question="Pourquoi souhaitez-vous rejoindre Orvanne ?",
            limite=200,
            origine="saisie",
            obligatoire=False,
            ajoutee_le=horloge.maintenant(),
            statut="generee",
            reponse=REPONSE_ORVANNE,
            premier_jet=REPONSE_ORVANNE,
            rapport=RapportVerification(
                checks=[Check(id=i, status=CheckStatus.OK) for i in CHECKS_D_UNE_REPONSE]
            ).model_dump(mode="json"),
            passe=RapportPasse(
                affirmations=[], version_prompt="v1", modele="modele-de-demo"
            ).model_dump(mode="json"),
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

with Session(engine) as session, session.begin():
    importer_annonces(session, depot, horloge)
    # L'Offre d'alerte tirée au sort (#87) : évaluée « passer », elle arrive pourtant en tête du
    # Tri, sans score, jusqu'au premier geste de l'utilisateur.
    verdalia = evaluer_offre_fictive(session, "Verdalia", verdict="passer", score=38.0)
    ajouter_a_labelliser(session, verdalia, f"alerte_{verdalia}", horloge, origine="alerte")
    # L'Offre `tirage` (#103) : déjà évaluée « passer », tirée par la commande ponctuelle (la
    # seule « passer » encore tirable ; Verdalia est déjà au golden set), elle arrive au Tri
    # derrière Verdalia, sans score ni Verdict, jusqu'au geste de l'utilisateur.
    evaluer_offre_fictive(session, "Zephyrine", verdict="passer", score=41.0)
    tirer_pour_le_golden_set(
        session,
        horloge,
        effectifs={
            "pre_tri": 0,
            "critere_eliminatoire": 0,
            "passer": 1,
            "sous_condition": 0,
            "postuler": 0,
        },
    )
    # Deux Offres du golden set labellisées il y a trois semaines : le mode cohérence les
    # re-présente.
    il_y_a_trois_semaines = HorlogeReglable(horloge.maintenant() - dt.timedelta(days=21))
    for entreprise, valeur in (("Quasarion", "go"), ("Tramontane", "no_go")):
        offre = enregistrer_offre(
            session,
            vue_le=il_y_a_trois_semaines.maintenant(),
            source="Welcome to the Jungle",
            entreprise=entreprise,
            titre="Ingénieur data",
            ville="Paris",
            texte=f"Offre de {entreprise} : Python, SQL.",
        ).offre
        ajouter_a_labelliser(
            session, offre.id, f"{entreprise.lower()}_ingenieur_data", il_y_a_trois_semaines
        )
        session.flush()
        labelliser(session, depot, offre.id, valeur, il_y_a_trois_semaines)

# Deux Comparaisons à l'aveugle préparées (#71), comme par la commande `evaluation.comparaison` : la
# nouvelle version en B, puis en A.
with Session(engine) as session, session.begin():
    for entreprise, place in (("Marelune", "b"), ("Vespera", "a")):
        ancienne, nouvelle = (
            {
                "prompt": prompt,
                "modele": "modele-de-demo",
                "effort": "low",
                "motivation": f"{debut} chez {entreprise} : 95 \\% de bonnes réponses.",
                "accroche": f"{debut}, data scientist junior.",
            }
            for prompt, debut in (("v3", "Premier texte"), ("v4", "Second texte"))
        )
        session.add(
            Comparaison(
                serie="essai-e2e",
                prevues=2,
                id_golden=f"{entreprise.lower()}_ml",
                entreprise=entreprise,
                intitule="Ingénieur ML",
                lieu="Paris",
                texte=f"Offre de {entreprise} : CDI, Python.",
                ancienne=ancienne,
                nouvelle=nouvelle,
                nouvelle_en=place,
                preparee_le=horloge.maintenant(),
            )
        )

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
