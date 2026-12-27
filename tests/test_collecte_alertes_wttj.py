"""Le lecteur des alertes Welcome to the Jungle (`alerts@welcometothejungle.com`), fonction pure :
un email stocké donne ses Offres vues, avec le lien de suivi SendGrid de chacune (résolu ensuite
par `LiensDeSuivi`, jamais par le lecteur : l'URL cible n'est pas décodable du lien).

La fixture est un `.eml` synthétique qui reprend la structure HTML des emails réels (une table
`job-item` par Offre ; dans `job-item-inner`, l'entreprise, le titre, puis « Contrat - Ville »).
"""

from dataclasses import replace
from pathlib import Path

import pytest

from assistant_emploi.collecte.alertes.lecteur import AucuneOffre, MessageAlerte, OffreVue
from assistant_emploi.collecte.alertes.wttj import lire_wttj
from assistant_emploi.collecte.vocabulaire import ChampsCollectes
from assistant_emploi.messagerie.eml import analyser_eml

FIXTURES = Path(__file__).parent / "fixtures" / "alertes" / "wttj"


def _message(
    nom: str = "alerte.eml", remplacer: tuple[bytes, bytes] | None = None
) -> MessageAlerte:
    octets = (FIXTURES / nom).read_bytes()
    if remplacer:
        octets = octets.replace(*remplacer)
    brut = analyser_eml(1, octets, None)
    assert brut.recu_le is not None
    return MessageAlerte(
        expediteur=brut.expediteur,
        objet=brut.objet,
        recu_le=brut.recu_le,
        corps=brut.corps,
        corps_html=brut.corps_html,
    )


def _lien(n: int) -> str:
    """Le lien de suivi du titre de l'Offre `n` (pas le logo ni l'entreprise)."""
    return f"https://t.welcometothejungle.com/ls/click?upn=u001.fixture{n:02d}c"


def test_une_alerte_donne_l_entreprise_le_titre_le_contrat_et_la_ville_de_chaque_offre():
    offres = lire_wttj(_message()).offres

    assert offres == [
        OffreVue(
            titre="Data Scientist H/F",
            entreprise="Lumen Analytics",
            lieu="Paris",
            lien_de_suivi=_lien(1),
            collectes=ChampsCollectes(contrat="cdi"),
        ),
        OffreVue(
            titre="Ingénieur Machine Learning",
            entreprise="Atelier Fictif & Associés",
            lieu="Lyon",
            lien_de_suivi=_lien(2),
            collectes=ChampsCollectes(contrat="cdd"),
        ),
        OffreVue(
            titre="Stage Data Analyst",
            entreprise="Vectorielle Santé",
            lieu="Neuilly-sur-Seine",
            lien_de_suivi=_lien(3),
            collectes=ChampsCollectes(contrat="stage"),
        ),
        # Sans séparateur : un contrat seul n'est pas un lieu.
        OffreVue(
            titre="Product Designer",
            entreprise="Nuage Imaginaire",
            lien_de_suivi=_lien(4),
            collectes=ChampsCollectes(contrat="freelance"),
        ),
    ]


def test_un_email_sans_aucune_carte_leve_aucune_offre():
    with pytest.raises(AucuneOffre):
        lire_wttj(
            MessageAlerte("alerts@welcometothejungle.com", "x", _message().recu_le, "x", "<p>x</p>")
        )


@pytest.mark.parametrize(
    ("detail", "contrat", "lieu"),
    [
        ("CDI - Paris", "cdi", "Paris"),
        ("Temps partiel - Paris", None, "Paris"),  # contrat non reconnu : la ville reste la ville
        ("Autres - Paris", None, "Paris"),
        ("CDI - Saint-Denis", "cdi", "Saint-Denis"),  # tiret sans espaces : pas un séparateur
        ("Saint-Denis", None, "Saint-Denis"),
        ("Paris - La Défense", None, "Paris - La Défense"),  # tête inconnue : tout est le lieu
        ("CDI – Paris", "cdi", "Paris"),
        ("CDD — Lyon", "cdd", "Lyon"),
        ("Temps plein - Lyon", None, "Lyon"),
        ("Temps partiel", None, ""),
        ("Freelance", "freelance", ""),
    ],
)
def test_le_detail_contrat_ville_est_coupe_au_separateur(detail, contrat, lieu):
    html = (
        '<table class="job-item-inner"><tr><td><a href="https://t.example/a">Acme</a></td></tr>'
        '<tr><td><a href="https://t.example/b">Poste</a></td></tr>'
        f"<tr><td>{detail}</td></tr></table>"
    )
    message = replace(_message(), corps_html=html)

    (offre,) = lire_wttj(message).offres

    assert (offre.collectes.contrat, offre.lieu) == (contrat, lieu)


def test_une_carte_sans_lien_de_titre_est_ignoree_et_comptee():
    html = (
        '<table class="job-item-inner"><tr><td><a href="https://t.example/a">Acme</a></td></tr>'
        '<tr><td><a href="https://t.example/b">Poste</a></td></tr></table>'
        '<table class="job-item-inner"><tr><td><a href="https://t.example/c">Acme</a></td></tr>'
        "</table>"
    )

    lues = lire_wttj(replace(_message(), corps_html=html))

    assert [offre.titre for offre in lues.offres] == ["Poste"]
    assert lues.ignorees == 1
