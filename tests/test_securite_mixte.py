"""Mode mixte : une remarque de Claude de confiance forte ET contraire a une user story
approuvee est envoyee par l'orchestrateur ; les autres attendent la decision de l'utilisateur."""
import pytest

from src.agent_orchestrateur.orchestrateur import executer_pipeline
from src.agent_securite import revue_ia, securite
from src.common.schemas import ControleQA, RapportSecurite, RemarqueSecurite
from tests.sorties import BESOIN, SECU_OK, USER_STORIES

US = USER_STORIES.user_stories[0].id  # une user story approuvee


def _remarque(confiance="forte", user_story=US, rid="R1"):
    return RemarqueSecurite(id=rid, categorie="A01 · Contrôle d'accès", confiance=confiance, user_story=user_story,
                            fichier="app/routers/jeux_donnees.py", ligne=37, probleme="Tout utilisateur supprime")


@pytest.fixture
def revue(monkeypatch, tmp_path):
    monkeypatch.setenv("SECURITE_AUTO", "1")
    monkeypatch.setattr(securite, "controler_securite_statique", lambda b, d: ([], {}, []))

    def avec(*remarques):
        monkeypatch.setattr(revue_ia, "revue_owasp", lambda d, us: (
            ControleQA(nom=revue_ia.NOM, resultat="avertissement", detail="6 remarque(s)"), list(remarques)))
        return securite.controler_securite(str(tmp_path), str(tmp_path), user_stories=USER_STORIES)
    return avec


def test_remarque_sure_envoyee_au_developer(revue):
    rapport = revue(_remarque(), _remarque("moyenne", rid="R2"))
    assert not rapport.succes and list(rapport.corrections) == ["Developer"]
    assert "app/routers/jeux_donnees.py ligne 37" in rapport.corrections["Developer"][0]
    assert [r.auto for r in rapport.remarques] == [True, False]
    assert "1 envoyée(s) automatiquement" in rapport.controles[-1].detail
    assert len(rapport.avertissements) == 1  # seule R2 reste signalee


@pytest.mark.parametrize("remarque", [_remarque("moyenne"), _remarque(user_story=""), _remarque(user_story="US99")])
def test_pas_sure_reste_a_decider(revue, remarque):
    rapport = revue(remarque)
    assert rapport.succes and not rapport.remarques[0].auto


def test_desactive_ou_dernier_essai_reste_a_decider(revue, monkeypatch, tmp_path):
    monkeypatch.setenv("SECURITE_AUTO", "0")
    assert revue(_remarque()).succes
    monkeypatch.setenv("SECURITE_AUTO", "1")
    rapport = securite.controler_securite(str(tmp_path), str(tmp_path), user_stories=USER_STORIES, corriger_seul=False)
    assert rapport.succes and not rapport.remarques[0].auto


def test_pipeline_corrige_puis_garde_la_trace(agents):
    envoyee = _remarque().model_copy(update={"auto": True})
    premier = RapportSecurite(succes=False, erreurs=["x"], corrections={"Developer": ["x"]}, remarques=[envoyee])
    agents.controler_securite.side_effect = [premier, SECU_OK]
    resultat = executer_pipeline(BESOIN)
    assert resultat["succes"] is True and resultat["tentative_securite"] == 2
    assert agents.appliquer_corrections.call_args.args[0] == ["x"]
    [trace] = resultat["rapport_securite"].corrigees_auto
    assert trace.id == "A1" and trace.decision == "envoyee" and trace.note_decision == "automatiquement, essai 1"
    # au dernier essai, l'orchestrateur ne corrige plus seul
    assert agents.controler_securite.call_args_list[0].kwargs["corriger_seul"] is True


def test_cartes_corrigees_et_envoyees():
    from src.agent_form import app
    envoyee = _remarque().model_copy(update={"auto": True})
    assert "Envoyée automatiquement" in app._cartes_remarques([envoyee], "run-1")
    assert "data-remarque-action" not in app._cartes_remarques([envoyee], "run-1")
    trace = _remarque().model_copy(update={"id": "A1", "decision": "envoyee", "note_decision": "automatiquement, essai 1"})
    rapport = RapportSecurite(succes=True, corrigees_auto=[trace], controles=[ControleQA(nom="Secrets dans tout le projet", resultat="ok")])
    assert app._resume_etape("Sécurité", {"rapport_securite": rapport}) == \
        "1 contrôle(s) réussi(s) · revue de Claude : 1 remarque(s) (1 corrigée(s))"
