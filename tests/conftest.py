import os
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# Les tests ne doivent pas ecrire dans checkpoints/pipeline.sqlite : base en memoire.
os.environ.setdefault("CHECKPOINT_DB", ":memory:")
os.environ.setdefault("ATTENTE_RELANCE", "0")
# Les tests n'ecrivent pas dans logs/pipeline.log (le journal des vrais runs)
os.environ.setdefault("LOG_FICHIER", "")
# La file d'attente des tests reste en memoire (pas de checkpoints/file_attente.json)
os.environ.setdefault("FILE_ATTENTE_JSON", "")
# Pas d'analyse de la demande par Claude dans les tests (tests/test_analyse_demande.py l'active)
os.environ.setdefault("ANALYSE_DEMANDE", "0")
# Pas d'historique git dans les tests (plus rapide) : tests/test_historique_git.py l'active
os.environ.setdefault("HISTORIQUE_GIT", "0")
# Pas de revue de securite par Claude dans les tests : tests/test_revue_securite.py l'active
os.environ.setdefault("REVUE_SECURITE_IA", "0")
from tests import sorties  # noqa: E402


@pytest.fixture(autouse=True)
def _environnement_des_tests(monkeypatch):
    """Les tests ne dependent pas du .env de la machine : le conteneur AutoDev le charge.
    Un test qui veut une autre valeur la change lui-meme (monkeypatch.setenv)."""
    monkeypatch.setenv("ANALYSE_DEMANDE", "0")
    monkeypatch.setenv("REVUE_SECURITE_IA", "0")

SORTIES_PAR_DEFAUT = {
    "generer_user_stories": sorties.USER_STORIES,
    "modifier_user_stories": sorties.USER_STORIES_MODIFIEES,
    "generer_architecture": sorties.ARCHITECTURE,
    "generer_plan_et_tests": sorties.PLAN_TESTS,
    "reviser_tests": sorties.PLAN_TESTS,
    "generer_code": sorties.SORTIE_DEV,
    "appliquer_corrections": sorties.SORTIE_DEV,
    "lancer_tests": sorties.QA_OK,
    "generer_frontend": sorties.SORTIE_FRONTEND,
    "appliquer_corrections_frontend": sorties.SORTIE_FRONTEND,
    "lancer_tests_frontend": sorties.FE_OK,
    "generer_dockerisation": sorties.SORTIE_DOCKER,
    "appliquer_corrections_dockerisation": sorties.SORTIE_DOCKER,
    "valider_dockerisation": sorties.DOCKER_OK,
    "controler_securite": sorties.SECU_OK,
    "generer_tests_e2e": sorties.PLAN_E2E,
    "executer_tests_e2e": sorties.E2E_OK,
    "corriger_scenarios_e2e": None,
    "controler_code": ([], [], []),
    "retirer_imports_inutiles": [],
}


@pytest.fixture
def agents(tmp_path, monkeypatch):
    """Remplace tous les agents appeles par le graphe par des mocks qui
    reussissent du premier coup ; chaque test modifie ceux qui l'interessent
    (ex : agents.lancer_tests.return_value = QA_KO).
    Le test s'execute dans tmp_path : l'archivage des sorties en debut de run ne
    touche ni output/ ni archives/ du projet."""
    monkeypatch.chdir(tmp_path)
    # Les tests ne dependent pas du .env du poste : tests E2E actives par defaut
    monkeypatch.setenv("E2E_ACTIF", "1")
    with ExitStack() as pile:
        mocks = {
            nom: pile.enter_context(patch(f"src.agent_orchestrateur.noeuds.{nom}", return_value=sortie))
            for nom, sortie in SORTIES_PAR_DEFAUT.items()
        }
        yield SimpleNamespace(**mocks)
