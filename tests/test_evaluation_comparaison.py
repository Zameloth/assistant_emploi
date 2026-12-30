"""La préparation des Comparaisons à l'aveugle (#71) : `python -m
assistant_emploi.evaluation.comparaison` fait rédiger deux versions de l'assistant pour des Offres
go du golden set, sans rien écrire dans le Dépôt, et les range pour l'onglet Labels. Le LLM est
joué au port `SourceModeles` ; les outils de rédaction sont les vrais."""

import subprocess

import pytest
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from assistant_emploi.config import Settings
from assistant_emploi.depot.factice import depot_factice
from assistant_emploi.evaluation.comparaison import main
from assistant_emploi.evaluation.models import Comparaison
from assistant_emploi.llm import JournalCouts, SocleLLM
from assistant_emploi.llm.couts import AppelLLM

ANCIEN, NOUVEAU = "faux/ancien", "faux/nouveau"
GO_DU_PERSONA = 6


class Redacteur:
    """Joue l'agent de rédaction : écrit les deux brouillons par ses outils, les compile, rend sa
    sortie. Le texte écrit nomme le modèle, pour suivre chaque version."""

    def __init__(
        self,
        sans_motivation: str | None = None,
        panne_apres: int | None = None,
        compile_: bool = False,
        boucle: bool = False,
    ):
        self.sans_motivation = sans_motivation
        self.panne_apres = panne_apres
        self.boucle = boucle
        self.compile = compile_  # du vrai LaTeX : un seul test le paie
        self.runs = 0
        self.outils: set[str] = set()
        self.retours: list[ToolReturnPart] = []
        self.instructions: list[str] = []

    def fabrique(self, engine, reglages):
        return SocleLLM(_Source(self, reglages.llm_modele_redaction), JournalCouts(engine))

    def modele(self, nom: str):
        def repondre(messages, info):
            if self.boucle:
                return ModelResponse(parts=[ToolCallPart("ecrire_lettre", {"macros": {}})])
            if len(messages) == 1:
                self.runs += 1
                if self.panne_apres is not None and self.runs > self.panne_apres:
                    raise ModelAPIError(nom, "hébergeur en panne")
                self.outils = {o.name for o in info.function_tools}
                self.instructions.append(info.instructions)
                message = next(
                    p.content for p in messages[0].parts if isinstance(p, UserPromptPart)
                )
                macros = {"entreprise": "X", "poste": "Y"}
                if not (self.sans_motivation and self.sans_motivation in message):
                    macros["motivation"] = f"Motivation de {nom}."
                contenu = "eng_content" if "anglais" in message.split("\n")[0] else "fr_content"
                cv = {"contenu": contenu, "jobtitle": "ML", "cvaccroche": f"Accroche de {nom}."}
                return ModelResponse(
                    parts=[
                        ToolCallPart("ecrire_variante_cv", cv),
                        ToolCallPart("ecrire_lettre", {"macros": macros}),
                    ]
                )
            self.retours += [p for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
            if self.compile and len(messages) == 3:
                return ModelResponse(parts=[ToolCallPart("compiler_brouillons", {})])
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {})])

        return FunctionModel(repondre, model_name=nom)


class _Source:
    def __init__(self, redacteur: Redacteur, nom: str):
        self.redacteur, self.nom = redacteur, nom

    def modele(self, etage, prompt):
        return self.redacteur.modele(self.nom)


@pytest.fixture
def depot(tmp_path, persona):
    return depot_factice(persona, tmp_path / "depot")


@pytest.fixture
def lancer(engine, depot):
    def _lancer(redacteur: Redacteur, *arguments: str, serie: str = "essai") -> int:
        return main(
            ["--serie", serie, "--modele-ancienne", ANCIEN, "--modele-nouvelle", NOUVEAU]
            + list(arguments),
            reglages=Settings(_env_file=None),
            depot=depot,
            engine=engine,
            fabrique_socle=redacteur.fabrique,
        )

    return _lancer


def _preparees(engine) -> list[Comparaison]:
    with Session(engine) as session:
        return list(session.scalars(select(Comparaison).order_by(Comparaison.id)))


def _etat_du_clone(tmp_path) -> str:
    clone = tmp_path / "depot" / "clone"
    return subprocess.run(
        "git rev-parse HEAD; git status --porcelain",
        shell=True, cwd=clone, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip


def test_chaque_offre_go_est_redigee_par_les_deux_versions_sans_toucher_au_depot(
    engine, depot, lancer, tmp_path, compter, capsys
):
    avant = _etat_du_clone(tmp_path)
    redacteur = Redacteur(compile_=True)

    code = lancer(redacteur)

    assert code == 0
    comparaisons = _preparees(engine)
    go = {o.id for o in depot.golden_set().offres if o.label.valeur == "go"}
    assert {c.id_golden for c in comparaisons} == go and len(go) == GO_DU_PERSONA
    for c in comparaisons:
        assert c.ancienne["modele"] == ANCIEN and c.nouvelle["modele"] == NOUVEAU
        assert c.ancienne["motivation"] == f"Motivation de {ANCIEN}."
        assert c.nouvelle["accroche"] == f"Accroche de {NOUVEAU}."
    assert redacteur.outils == {"ecrire_variante_cv", "ecrire_lettre", "compiler_brouillons"}
    assert any(r.tool_name == "compiler_brouillons" for r in redacteur.retours)
    assert _etat_du_clone(tmp_path) == avant
    assert compter(AppelLLM) == 0  # le journal des coûts de production n'est pas touché
    assert "6 Comparaisons prêtes" in capsys.readouterr().out


def test_l_ordre_de_chaque_paire_est_tire_au_sort(engine, lancer):
    for i in range(6):
        lancer(Redacteur(), serie=f"essai{i}")

    places = [c.nouvelle_en for c in _preparees(engine)]

    # 36 tirages : une chance sur 10^8 de n'avoir pas au moins 4 fois chaque place.
    assert len(places) == 36
    assert min(places.count("a"), places.count("b")) >= 4


def test_la_lettre_de_l_offre_n_est_pas_un_exemple_de_style(engine, lancer):
    redacteur = Redacteur()

    lancer(redacteur)

    sans = [i for i in redacteur.instructions if "lettre_lumen_analytics" not in i]
    lumen = [c for c in _preparees(engine) if c.entreprise.startswith("Lumen Analytics")]
    assert lumen and len(sans) == 2 * len(lumen)


def test_offres_limite_le_nombre_de_comparaisons(engine, lancer):
    lancer(Redacteur(), "--offres", "2")

    assert len(_preparees(engine)) == 2


def test_une_redaction_sans_motivation_ecarte_l_offre_et_le_dit(engine, depot, lancer, capsys):
    go = next(o for o in depot.golden_set().offres if o.label.valeur == "go")

    lancer(Redacteur(sans_motivation=go.texte.strip().split("\n")[0]))

    assert go.id not in {c.id_golden for c in _preparees(engine)}
    assert len(_preparees(engine)) == GO_DU_PERSONA - 1
    assert {c.prevues for c in _preparees(engine)} == {GO_DU_PERSONA}
    assert go.id in capsys.readouterr().out


def test_une_panne_du_fournisseur_garde_les_paires_deja_payees(engine, lancer, capsys):
    code = lancer(Redacteur(panne_apres=5))

    assert code == 1
    assert len(_preparees(engine)) == 2
    assert "2 Comparaisons prêtes" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments",
    [
        ["--modele-nouvelle", ANCIEN],  # les deux mêmes versions
        ["--nouvelle", "v999"],
        ["--serie", "../x"],
        ["--offres", "0"],
    ],
)
def test_des_arguments_invalides_sont_refuses_avant_tout_appel(lancer, arguments):
    redacteur = Redacteur()

    with pytest.raises(SystemExit):
        lancer(redacteur, *arguments)

    assert redacteur.runs == 0


def test_une_serie_deja_preparee_est_refusee(lancer, capsys):
    lancer(Redacteur(), "--offres", "1")
    redacteur = Redacteur()

    assert lancer(redacteur, "--offres", "1") == 1
    assert redacteur.runs == 0
    assert "essai" in capsys.readouterr().err


def test_un_agent_qui_tourne_en_boucle_ecarte_l_offre_au_lieu_d_arreter_la_commande(
    engine, lancer, capsys
):
    assert lancer(Redacteur(boucle=True), "--offres", "1") == 1

    assert _preparees(engine) == []
    assert "Écartées" in capsys.readouterr().out
