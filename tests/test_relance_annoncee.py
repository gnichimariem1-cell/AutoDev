"""Relance annoncee : ce qui sera refait (etapes, appels IA, etapes gardees, code), puis
confirmation avant de partir."""
from src.agent_form import app
from src.agent_orchestrateur.orchestrateur import executer_pipeline
from tests.sorties import BESOIN


def test_annonce_de_la_relance(agents):
    id_run = executer_pipeline(BESOIN)["id_run"]
    e2e = app.annonce_relance(id_run, "Tests E2E")
    assert "1 étape(s) refaite(s), dont 0 appel(s) aux agents IA" in e2e
    assert "Gardées, ni refaites ni repayées : Product Owner" in e2e
    assert "version n°" in e2e  # le code sera remis tel qu'avant
    po = app.annonce_relance(id_run, "Product Owner")
    assert "Tout le run est refait" in po and "12 étape(s) refaite(s), dont 7 appel(s)" in po
    assert app.annonce_relance("", "Tests E2E") == ""


def test_relance_demande_confirmation():
    ligne, bouton = app.preparer_relance("run-x", "Developer")
    assert ligne["visible"] is True and bouton["value"] == "Confirmer : refaire 9 étape(s)"
    assert app.preparer_relance("run-x", "Product Owner")[1]["variant"] == "stop"
    assert app.preparer_relance("run-x", "La ou il s'est arrete (QA backend)")[1]["value"] == "Confirmer la reprise"
    assert app.preparer_relance("", "Developer")[0]["visible"] is False
    assert app.desarmer_relance()["visible"] is False
