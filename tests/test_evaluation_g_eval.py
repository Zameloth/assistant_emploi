"""Le juge G-Eval de la rédaction (#72) : `python -m assistant_emploi.evaluation.g_eval` mesure
son accord avec les Comparaisons à l'aveugle (`calibrer`), et ne sert de pré-filtre
(`pre-filtrer`) qu'à partir de 80 % d'accord. Le LLM est joué au port `SourceModeles`."""

import datetime as dt
import re

import pytest
from balises_support import entre_balises
from comparaison_support import Redacteur
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from assistant_emploi.config import Settings
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.depot.fichiers import ChoixDeComparaison, VersionComparee
from assistant_emploi.evaluation.g_eval import main
from assistant_emploi.horloge import PARIS, HorlogeReglable
from assistant_emploi.llm import JournalCouts, SocleLLM
from assistant_emploi.llm.couts import AppelLLM

ANCIEN, NOUVEAU = "faux/ancien", "faux/nouveau"
GO_DU_PERSONA = 6
CRITERES = {
    "element_propre_a_l_entreprise",
    "lien_avec_le_profil",
    "fil_de_l_optimisation",
    "interdits_stylistiques",
}


class Juge:
    """Joue le juge : chaque critère reçoit la note écrite dans la motivation (« note 4 »), ou
    celle du modèle qui l'a rédigée. Les autres prompts vont au `redacteur`."""

    def __init__(self, notes=None, redacteur=None, panne_apres=None, muet_sur=None):
        self.notes = notes or {}
        self.redacteur = redacteur or Redacteur()
        self.panne_apres = panne_apres
        self.muet_sur = muet_sur
        self.messages: list[str] = []
        self.instructions: set[str] = set()

    def fabrique(self, engine, reglages):
        juge = self

        class Source:
            def modele(self, etage, prompt):
                nom = reglages.llm_modele_redaction
                if prompt.nom != "g_eval_redaction":
                    return juge.redacteur.modele(nom)
                return FunctionModel(juge.repondre, model_name=nom)

        return SocleLLM(Source(), JournalCouts(engine))

    def repondre(self, messages, info):
        message = next(p.content for p in messages[0].parts if isinstance(p, UserPromptPart))
        if self.panne_apres is not None and len(self.messages) >= self.panne_apres:
            raise ModelAPIError("juge", "hébergeur en panne")
        self.messages.append(message)
        self.instructions.add(info.instructions)
        [texte] = entre_balises(message, "textes")
        if self.muet_sur and self.muet_sur in texte:
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {})])
        ecrite = re.search(r"note (\d)", texte)
        note = int(ecrite[1]) if ecrite else next(n for m, n in self.notes.items() if m in texte)
        avis = {critere: {"raison": "Vu.", "note": note} for critere in CRITERES}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, avis)])


@pytest.fixture
def depot(tmp_path, persona):
    return depot_factice(persona, tmp_path / "depot")


@pytest.fixture
def lancer(engine, depot):
    def _lancer(juge: Juge, *arguments: str) -> int:
        return main(
            list(arguments),
            reglages=Settings(_env_file=None),
            depot=depot,
            engine=engine,
            horloge=HorlogeReglable(dt.datetime(2026, 12, 30, 9, tzinfo=PARIS)),
            fabrique_socle=juge.fabrique,
        )

    return _lancer


@pytest.fixture
def choisir(depot):
    """Écrit un Choix de Comparaison dont chaque texte dit la note que le juge lui donnera."""
    numeros = iter(range(1, 100))

    def _choisir(choix: str, *, ancienne: int, nouvelle: int, offre=None) -> None:
        numero = next(numeros)

        def version(nom: str, note: int) -> VersionComparee:
            return VersionComparee(
                prompt=f"prompt-{nom}",
                modele=f"modele-{nom}",
                effort="low",
                motivation=f"Motivation {numero}, note {note}, 95 \\% de réponses justes.",
                accroche="Data scientist junior.",
            )

        depot.ecrire_choix_de_comparaison(
            ChoixDeComparaison(
                id=f"serie-{numero:02}",
                serie="serie",
                prevues=10,
                offre=offre or "01_lumen_ml_engineer_junior",
                entreprise="Lumen Analytics",
                intitule="ML Engineer junior",
                choix=choix,
                nouvelle_en="b",
                donnee_le=dt.date(2026, 12, 30),
                ancienne=version("ancienne", ancienne),
                nouvelle=version("nouvelle", nouvelle),
            )
        )

    return _choisir


def _cinq_choix(choisir, accords: int) -> None:
    for i in range(5):
        choisir("nouvelle" if i < accords else "ancienne", ancienne=2, nouvelle=4)


def test_la_calibration_rapporte_l_accord_avec_les_comparaisons_a_l_aveugle(
    choisir, lancer, compter, capsys
):
    choisir("nouvelle", ancienne=2, nouvelle=4)
    choisir("ancienne", ancienne=5, nouvelle=4)
    choisir("egalite", ancienne=3, nouvelle=3)
    choisir("ancienne", ancienne=2, nouvelle=4)

    assert lancer(Juge(), "calibrer") == 0

    sortie = capsys.readouterr().out
    assert "75,0 % (3/4)" in sortie
    assert "serie-04" in sortie and "serie-01" not in sortie  # le seul désaccord
    assert compter(AppelLLM) == 0  # le journal des coûts de production n'est pas touché


def test_une_egalite_que_le_juge_departage_est_un_desaccord(choisir, lancer, capsys):
    choisir("egalite", ancienne=3, nouvelle=4)

    lancer(Juge(), "calibrer")

    assert "0,0 % (0/1)" in capsys.readouterr().out


def test_le_juge_note_chaque_texte_seul_sans_savoir_quelle_version_l_a_ecrit(choisir, lancer):
    choisir("nouvelle", ancienne=2, nouvelle=4)
    juge = Juge()

    lancer(juge, "calibrer")

    assert len(juge.messages) == 2
    for message in juge.messages:
        assert not re.search("ancienne|nouvelle|prompt-|modele-", message)
        assert "serving avec FastAPI" in entre_balises(message, "offre")[0]
        assert "95 % de réponses justes" in entre_balises(message, "textes")[0]  # sans LaTeX
    [instructions] = juge.instructions
    assert "n'hésitez pas à me contacter" in instructions  # les interdits du CLAUDE.md


def test_une_sortie_invalide_du_juge_compte_comme_un_desaccord(choisir, lancer, capsys):
    choisir("nouvelle", ancienne=2, nouvelle=4)
    choisir("nouvelle", ancienne=1, nouvelle=5)

    assert lancer(Juge(muet_sur="note 5"), "calibrer") == 0

    assert "50,0 % (1/2)" in capsys.readouterr().out


def test_une_comparaison_dont_l_offre_a_quitte_le_golden_set_est_ecartee_et_dite(
    choisir, lancer, capsys
):
    choisir("nouvelle", ancienne=2, nouvelle=4)
    choisir("nouvelle", ancienne=2, nouvelle=4, offre="99_disparue")

    lancer(Juge(), "calibrer")

    sortie = capsys.readouterr().out
    assert "100,0 % (1/1)" in sortie
    assert "serie-02" in sortie


def test_sans_comparaison_la_calibration_est_refusee(lancer, capsys):
    juge = Juge()

    assert lancer(juge, "calibrer") == 1

    assert juge.messages == []
    assert "aucune Comparaison" in capsys.readouterr().err


def _pre_filtrer(lancer, juge: Juge, *arguments: str) -> int:
    return lancer(
        juge, "pre-filtrer", "--modele-ancienne", ANCIEN, "--modele-nouvelle", NOUVEAU, *arguments
    )


def test_sans_calibration_le_pre_filtre_refuse_avant_tout_appel(lancer, capsys):
    juge = Juge(notes={ANCIEN: 2, NOUVEAU: 4})

    assert _pre_filtrer(lancer, juge) == 1

    assert juge.messages == [] and juge.redacteur.runs == 0
    assert "pas calibré" in capsys.readouterr().err


def test_en_dessous_de_80_pour_cent_d_accord_le_pre_filtre_refuse(choisir, lancer, capsys):
    _cinq_choix(choisir, accords=3)
    lancer(Juge(), "calibrer")
    juge = Juge(notes={ANCIEN: 2, NOUVEAU: 4})

    assert _pre_filtrer(lancer, juge) == 1

    assert juge.messages == [] and juge.redacteur.runs == 0
    assert "60,0 % (3/5)" in capsys.readouterr().err


def test_a_80_pour_cent_le_pre_filtre_conseille_la_comparaison_a_une_version_meilleure(
    choisir, lancer, compter, capsys
):
    _cinq_choix(choisir, accords=4)
    lancer(Juge(), "calibrer")
    juge = Juge(notes={ANCIEN: 2, NOUVEAU: 4})

    assert _pre_filtrer(lancer, juge) == 0

    assert juge.redacteur.runs == 2 * GO_DU_PERSONA
    assert len(juge.messages) == 2 * GO_DU_PERSONA
    assert compter(AppelLLM) == 0
    sortie = capsys.readouterr().out
    assert "80,0 % (4/5)" in sortie
    assert "6 pour la nouvelle, 0 égalité, 0 pour l'ancienne" in sortie
    assert "vaut une Comparaison à l'aveugle" in sortie


def test_le_pre_filtre_ecarte_une_version_que_le_juge_trouve_moins_bonne(choisir, lancer, capsys):
    _cinq_choix(choisir, accords=5)
    lancer(Juge(), "calibrer")

    assert _pre_filtrer(lancer, Juge(notes={ANCIEN: 4, NOUVEAU: 2}), "--offres", "2") == 0

    sortie = capsys.readouterr().out
    assert "0 pour la nouvelle, 0 égalité, 2 pour l'ancienne" in sortie
    assert "à retravailler" in sortie


def test_le_pre_filtre_ne_conclut_pas_quand_les_sorties_manquantes_peuvent_tout_changer(
    choisir, lancer, capsys
):
    _cinq_choix(choisir, accords=5)
    lancer(Juge(), "calibrer")

    juge = Juge(notes={ANCIEN: 4, NOUVEAU: 2}, muet_sur=NOUVEAU)
    assert _pre_filtrer(lancer, juge) == 1

    assert "sans avis" in capsys.readouterr().out


@pytest.mark.parametrize(
    "autre_juge", [["--modele-juge", "faux/autre-juge"], ["--effort-juge", "high"]]
)
def test_la_calibration_ne_vaut_que_pour_la_meme_version_du_juge(
    choisir, lancer, capsys, autre_juge
):
    _cinq_choix(choisir, accords=5)
    lancer(Juge(), "calibrer")
    juge = Juge(notes={ANCIEN: 2, NOUVEAU: 4})

    assert _pre_filtrer(lancer, juge, *autre_juge) == 1

    assert juge.redacteur.runs == 0
    assert "pas calibré" in capsys.readouterr().err


def test_un_interdit_ajoute_au_claude_md_demande_une_nouvelle_calibration(
    choisir, lancer, depot, capsys
):
    _cinq_choix(choisir, accords=5)
    lancer(Juge(), "calibrer")
    depot.ajouter_interdit_stylistique("« véritable passion »")
    juge = Juge(notes={ANCIEN: 2, NOUVEAU: 4})

    assert _pre_filtrer(lancer, juge) == 1

    assert juge.messages == [] and juge.redacteur.runs == 0
    assert "pas calibré" in capsys.readouterr().err


def test_la_derniere_calibration_l_emporte(choisir, lancer):
    _cinq_choix(choisir, accords=5)
    lancer(Juge(), "calibrer")
    for _ in range(3):
        choisir("ancienne", ancienne=2, nouvelle=4)
    lancer(Juge(), "calibrer")  # 5 accords sur 8

    assert _pre_filtrer(lancer, Juge(notes={ANCIEN: 2, NOUVEAU: 4})) == 1


def test_une_panne_pendant_la_calibration_n_enregistre_rien(choisir, lancer, capsys):
    _cinq_choix(choisir, accords=5)

    assert lancer(Juge(panne_apres=3), "calibrer") == 1
    assert "interrompue" in capsys.readouterr().err

    assert _pre_filtrer(lancer, Juge(notes={ANCIEN: 2, NOUVEAU: 4})) == 1
    assert "pas calibré" in capsys.readouterr().err
