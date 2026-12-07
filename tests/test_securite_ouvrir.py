"""Un run « A DECIDER » choisi dans Runs existants s'ouvre dans Run en cours (ou est le bouton Valider)."""
from src.agent_form import app


def test_bouton_pour_un_run_a_decider(monkeypatch):
    monkeypatch.setattr(app, "run_en_cours", lambda: False)
    monkeypatch.setattr(app, "run_archive", lambda r: False)
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: {"id_run": id_run, "_a_decider": True})
    bouton = app.approbation_pour("run-1")
    assert bouton["visible"] is True and bouton["value"] == "Décider et continuer dans « Run en cours »"
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: {"id_run": id_run, "succes": True})
    assert app.approbation_pour("run-1")["visible"] is False
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: {"id_run": id_run, "_a_decider": True})
    monkeypatch.setattr(app, "run_en_cours", lambda: True)
    assert app.approbation_pour("run-1")["visible"] is False
