"""Ce que les tests de la détection des transitions partagent : le Dépôt emploi fabriqué, les
`.eml` synthétiques de `fixtures/transitions` et un classement LLM simulé."""

import datetime as dt
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
import yaml
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.horloge import PARIS
from assistant_emploi.messagerie.factice import MessagerieFactice
from assistant_emploi.suivi.cache import mettre_a_jour_cache

RACINE = Path(__file__).resolve().parents[1]
PERSONA = RACINE / "tests" / "fixtures" / "persona"
EMAILS = RACINE / "tests" / "fixtures" / "transitions"
INSTANT = datetime(2026, 12, 10, 9, 0, tzinfo=PARIS)


def _suivi(etat, entreprise, intitule, *, envoi, contacts=(), evenements=()):
    suivi = {
        "etat": etat,
        "offre": {
            "intitule": intitule,
            "entreprise": entreprise,
            "url": "https://example.com/offre",
            "source": "LinkedIn",
        },
        "contacts": list(contacts),
        "evenements": list(evenements),
    }
    if envoi:
        suivi["envoi"] = {"date": envoi, "source": "LinkedIn"}
        suivi["evenements"].insert(0, {"date": envoi, "type": "envoi"})
    return suivi


SUIVIS = {
    "Ardoise_2026-10-01": _suivi(
        "abandonnee",
        "Ardoise",
        "Data Analyst",
        envoi=None,
        contacts=[{"nom": "Marie Colin", "email": "marie@ardoise.example.org"}],
    ),
    "Brumeval_2026-11-02": _suivi(
        "envoyee",
        "Brumeval",
        "Data Analyst",
        envoi=dt.date(2026, 11, 2),
        contacts=[{"nom": "Robin Lambert", "email": "robin@brumeval.example.org"}],
    ),
    "Cobaltix_2026-11-03": _suivi(
        "envoyee", "Cobaltix", "Ingénieur BI", envoi=dt.date(2026, 11, 3)
    ),
    "Dunelec_2026-09-01": _suivi(
        "sans_reponse", "Dunelec", "Data Engineer", envoi=dt.date(2026, 9, 1)
    ),
    "Atelier-Quantique_2026-11-05": _suivi(
        "prete",
        "Atelier Quantique",
        "Ingénieur Machine Learning junior",
        envoi=None,
        contacts=[{"nom": "Julie Perrin", "email": "julie@atelier-quantique.example.net"}],
    ),
}


@pytest.fixture(name="depot")
def depot_transitions(tmp_path, engine):
    source = tmp_path / "persona"
    shutil.copytree(PERSONA, source)
    shutil.rmtree(source / "Candidatures")
    for dossier, suivi in SUIVIS.items():
        (source / "Candidatures" / dossier).mkdir(parents=True)
        (source / "Candidatures" / dossier / "suivi.yaml").write_text(
            yaml.safe_dump(suivi, allow_unicode=True), encoding="utf-8"
        )
    depot = depot_factice(source, tmp_path / "depot")
    mettre_a_jour_cache(depot, engine)
    return depot


CLASSEMENTS = {
    "Suite à votre candidature": {"classe": "refus"},
    "Proposition d'entretien technique": {
        "classe": "entretien",
        "date_entretien": "2026-12-15T14:30:00+01:00",
        "type_entretien": "technique",
    },
    "Votre candidature au poste d'Ingénieur BI": {
        "classe": "refus",
        "dossier": "Cobaltix_2026-11-03",
    },
    "Accusé de réception": {"classe": "accuse_reception"},
    "Bonne nouvelle pour Ardoise": {"classe": "reponse"},
    "Votre profil": {"classe": "profil_transmis"},
    "Quelques précisions": {"classe": "reponse"},
    "Votre candidature chez Dunelec": {
        "classe": "entretien",
        "date_entretien": "2026-12-14T11:00:00+01:00",
        "type_entretien": "rh",
    },
}


class ClassementSimule:
    """Un `SourceModeles` qui classe d'après l'objet du message ; compte ses appels."""

    def __init__(self, classements=CLASSEMENTS, *, en_panne: tuple[str, ...] = ()):
        self.classements = classements
        self.en_panne = en_panne
        """Les objets dont le classement échoue (le fournisseur répond en erreur)."""
        self.appels = 0

    def modele(self, etage, prompt):
        def repondre(messages, info):
            self.appels += 1
            texte = json.dumps([m.parts[-1].content for m in messages], ensure_ascii=False)
            if any(objet in texte for objet in self.en_panne):
                raise RuntimeError("le fournisseur ne répond pas")
            sortie = next(
                (v for objet, v in self.classements.items() if objet in texte), {"classe": "autre"}
            )
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].name, sortie)], model_name="simule"
            )

        return FunctionModel(repondre, model_name="simule")


@pytest.fixture(name="classement")
def classement_simule():
    return ClassementSimule()


def boite_de(*fichiers: str) -> MessagerieFactice:
    boite = MessagerieFactice()
    for fichier in fichiers:
        dossier = {"INBOX": "INBOX", "Sent": "Sent"}[fichier.split("/")[0]]
        boite.deposer(dossier, (EMAILS / fichier).read_bytes())
    return boite
