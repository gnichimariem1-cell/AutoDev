"""L'etape Securite dans le pipeline : apres la Validation Docker, avant l'Agent E2E."""
from src.agent_orchestrateur.orchestrateur import executer_pipeline
from src.agent_securite import securite
from src.common.schemas import RapportSecurite, ControleQA
from tests.sorties import BESOIN, SECU_OK, SECU_KO, QA_KO


def test_securite_ok_puis_agent_e2e(agents):
    resultat = executer_pipeline(BESOIN)
    assert resultat["succes"] is True
    assert resultat["rapport_securite"].succes and resultat["tentative_securite"] == 1
    agents.controler_securite.assert_called_once()
    agents.generer_tests_e2e.assert_called_once()


def test_probleme_corrige_par_le_developer_puis_tests_relances(agents):
    agents.controler_securite.side_effect = [SECU_KO, SECU_OK]
    resultat = executer_pipeline(BESOIN)
    assert resultat["succes"] is True and resultat["tentative_securite"] == 2
    erreurs = agents.appliquer_corrections.call_args.args[0]
    assert erreurs == ["Secret ecrit dans le code : app/config.py ligne 3"]
    # apres la correction du code, les tests du backend sont relances
    assert agents.lancer_tests.call_count == 2
    agents.appliquer_corrections_frontend.assert_not_called()


def test_chaque_probleme_va_a_son_agent(agents):
    ko = RapportSecurite(succes=False, erreurs=["a", "b"], corrections={"Frontend": ["a"], "Dockerization": ["b"]})
    agents.controler_securite.side_effect = [ko, SECU_OK]
    executer_pipeline(BESOIN)
    assert agents.appliquer_corrections_frontend.call_args.args[0] == ["a"]
    assert agents.appliquer_corrections_dockerisation.call_args.args[0] == ["b"]
    agents.appliquer_corrections.assert_not_called()


def test_tests_casses_par_la_correction_repartent_au_developer(agents):
    agents.controler_securite.side_effect = [SECU_KO, SECU_OK]
    agents.lancer_tests.side_effect = [agents.lancer_tests.return_value, QA_KO]
    resultat = executer_pipeline(BESOIN)
    regressions = agents.controler_securite.call_args_list[1].args[2]
    assert regressions and "tests" in regressions[0].lower()
    assert resultat["regressions_securite"] == []


def test_echec_apres_3_tentatives(agents):
    agents.controler_securite.return_value = SECU_KO
    resultat = executer_pipeline(BESOIN)
    assert resultat["succes"] is False and resultat["etape"] == "securite"
    assert resultat["tentative_securite"] == 3
    assert agents.appliquer_corrections.call_count == 2
    agents.generer_tests_e2e.assert_not_called()


def test_regressions_bloquent_et_revue_ia_affichee(tmp_path, monkeypatch):
    monkeypatch.setattr(securite, "controler_securite_statique", lambda b, d: ([], {}, []))
    rapport = securite.controler_securite(str(tmp_path), str(tmp_path), ["tests unitaires : 2 en echec"])
    assert not rapport.succes and list(rapport.corrections) == ["Developer"]
    assert [c.nom for c in rapport.controles] == ["Tests toujours verts après la correction", "Revue OWASP Top 10 (IA)"]
    assert rapport.controles[-1].resultat == "non verifie"


def test_carte_et_tableau_securite():
    from src.agent_form import app
    rapport = RapportSecurite(succes=True, avertissements=["x"], controles=[
        ControleQA(nom="Secrets dans tout le projet", resultat="ok"),
        ControleQA(nom="Docker bien fermé", resultat="avertissement", detail="image sans version fixe"),
        ControleQA(nom="Revue OWASP Top 10 (IA)", resultat="non verifie")])
    resultat = {"rapport_securite": rapport, "tentative_securite": 1}
    assert app._resume_etape("Sécurité", resultat) == "1 contrôle(s) réussi(s) · 1 avertissement(s)"
    assert "Sécurité" in app.SECTIONS and "Sécurité" in app.ETAPES_REJOUABLES
