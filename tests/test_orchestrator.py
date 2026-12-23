from src.agent_orchestrateur.orchestrateur import executer_pipeline
from src.common.schemas import RapportValidationDocker
from tests.sorties import BESOIN, QA_KO, FE_KO, DOCKER_KO


def test_pipeline_reussit_du_premier_coup(agents):
    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is True
    assert resultat["tentative_backend"] == 1
    assert resultat["tentative_frontend"] == 1
    agents.appliquer_corrections.assert_not_called()
    agents.appliquer_corrections_frontend.assert_not_called()


def test_pipeline_echoue_apres_3_tentatives_backend(agents):
    agents.lancer_tests.return_value = QA_KO

    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is False
    assert resultat["etape"] == "backend"
    assert resultat["tentative_backend"] == 3
    # 3 tentatives, revision des tests par le Test Agent, puis 3 nouvelles tentatives
    agents.reviser_tests.assert_called_once()
    assert resultat["tests_revises"] is True
    assert agents.lancer_tests.call_count == 6
    assert agents.appliquer_corrections.call_count == 4
    agents.generer_frontend.assert_not_called()


def test_pipeline_echoue_apres_3_tentatives_frontend(agents):
    agents.lancer_tests_frontend.return_value = FE_KO

    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is False
    assert resultat["etape"] == "frontend"
    assert resultat["tentative_frontend"] == 3
    assert agents.appliquer_corrections_frontend.call_count == 2
    agents.generer_frontend.assert_called_once()


def test_pipeline_echoue_apres_3_tentatives_docker(agents):
    agents.valider_dockerisation.return_value = DOCKER_KO

    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is False
    assert resultat["etape"] == "docker"
    assert resultat["tentative_docker"] == 3
    assert agents.appliquer_corrections_dockerisation.call_count == 2


def test_pipeline_reussit_si_docker_non_joignable(agents):
    agents.valider_dockerisation.return_value = RapportValidationDocker(docker_disponible=False, succes=False)

    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is True
    assert resultat["rapport_validation_docker"].docker_disponible is False
    agents.valider_dockerisation.assert_called_once()
    agents.appliquer_corrections_dockerisation.assert_not_called()


def test_pipeline_ne_corrige_pas_une_erreur_environnement_docker(agents):
    agents.valider_dockerisation.return_value = RapportValidationDocker(
        docker_disponible=True, succes=False, erreurs=["ports : 8000 occupe"], erreur_environnement=True
    )

    resultat = executer_pipeline(BESOIN)

    assert resultat["succes"] is False
    assert resultat["etape"] == "docker"
    assert resultat["tentative_docker"] == 1
    agents.appliquer_corrections_dockerisation.assert_not_called()


def test_message_de_fin_de_run_dit_le_meme_statut_que_l_interface():
    """Issue #12 : le journal n'annonce plus SUCCES pour un run en ECHECS E2E ou en VALIDATION INCOMPLETE."""
    from types import SimpleNamespace as NS
    from src.agent_orchestrateur.orchestrateur import message_fin_de_run
    besoin = NS(titre_projet="Salles")
    reussi = NS(echecs=[], docker_disponible=True, navigateur=True, erreurs=[])
    assert "avec SUCCES" in message_fin_de_run({"besoin": besoin, "rapport_e2e": reussi})
    en_echec = NS(echecs=["E08", "E25"], docker_disponible=True, navigateur=True, erreurs=[])
    message = message_fin_de_run({"besoin": besoin, "rapport_e2e": en_echec})
    assert "ECHECS E2E" in message and "SUCCES" not in message and "2 scenario" in message
    sans_docker = NS(docker_disponible=False)
    message = message_fin_de_run({"besoin": besoin, "rapport_validation_docker": sans_docker})
    assert "VALIDATION INCOMPLETE" in message and "SUCCES" not in message
