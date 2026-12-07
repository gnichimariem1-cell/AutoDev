"""Decisions sur les remarques de securite de Claude : Envoyer au Developer, ou Ignorer."""
from types import SimpleNamespace

import pytest

from src.agent_securite import decisions
from src.common.schemas import RapportSecurite, RemarqueSecurite
from tests.sorties import QA_OK, QA_KO

R1 = RemarqueSecurite(id="R1", categorie="A01 · Contrôle d'accès", confiance="forte", user_story="US4",
                      fichier="app/routers/jeux_donnees.py", ligne=37, probleme="Tout utilisateur supprime un jeu",
                      proposition="exiger_roles(CHERCHEUR, CHEF)")


@pytest.fixture
def etat(tmp_path, monkeypatch):
    monkeypatch.setattr(decisions, "DOSSIER_DECISIONS", tmp_path / "securite")
    appels = SimpleNamespace(corrections=[], restaures=[], versions=[])
    monkeypatch.setattr(decisions, "appliquer_corrections", lambda erreurs, dossier: appels.corrections.append(erreurs))
    monkeypatch.setattr(decisions, "restaurer_tests", lambda dossier, originaux: appels.restaures.append(originaux))
    monkeypatch.setattr(decisions, "lancer_tests", lambda dossier: QA_OK)
    monkeypatch.setattr(decisions.instantanes, "enregistrer",
                        lambda dossier, id_run, etape, libelle=None: appels.versions.append(libelle) or {"n": 31})
    valeurs = {"id_run": "run-1", "dossier_backend": "output/backend", "dossier_docker": "output",
               "tests_originaux": {"tests/test_a.py": "x"},
               "rapport_securite": RapportSecurite(succes=True, remarques=[R1])}
    return valeurs, appels


def test_ignorer_garde_la_raison(etat):
    valeurs, appels = etat
    message = decisions.decider(valeurs, "R1", "ignoree", "casse le https local")
    assert "ignorée" in message and appels.corrections == []
    [r] = decisions.avec_decisions("run-1", [R1])
    assert r.decision == "ignoree" and r.note_decision == "casse le https local"
    assert "déjà décidée" in decisions.decider(valeurs, "R1", "envoyee")


def test_envoyer_corrige_relance_les_tests_et_garde_une_version(etat):
    valeurs, appels = etat
    message = decisions.decider(valeurs, "R1", "envoyee")
    consigne = appels.corrections[0][0]
    assert "app/routers/jeux_donnees.py ligne 37" in consigne and "exiger_roles" in consigne
    assert appels.restaures == [{"tests/test_a.py": "x"}]  # les tests restent ceux du Test Agent
    assert appels.versions == ["après la remarque R1 (Developer)"]
    [r] = decisions.avec_decisions("run-1", [R1])
    assert r.decision == "envoyee" and r.note_decision == "tests 5/5 ✓ · version n° 31"
    assert "Relance les Tests E2E" in message


def test_envoyer_tests_casses_le_dit(etat, monkeypatch):
    valeurs, _ = etat
    monkeypatch.setattr(decisions, "lancer_tests", lambda dossier: QA_KO)
    decisions.decider(valeurs, "R1", "envoyee")
    assert "✗ : relancer à partir de « QA backend »" in decisions.avec_decisions("run-1", [R1])[0].note_decision


def test_remarque_introuvable(etat):
    valeurs, _ = etat
    assert "introuvable" in decisions.decider(valeurs, "R9", "ignoree")


def test_cartes_avec_boutons_puis_decision(etat):
    from src.agent_form import app
    html = app._cartes_remarques([R1], "run-1")
    assert 'data-remarque-action="envoyer|run-1|R1"' in html and 'data-remarque-action="ignorer|run-1|R1"' in html
    assert "data-remarque-action" not in app._cartes_remarques([R1])  # sans run : pas de bouton
    decidee = R1.model_copy(update={"decision": "envoyee", "note_decision": "tests 5/5 ✓"})
    html = app._cartes_remarques([decidee], "run-1")
    assert "data-remarque-action" not in html and "envoyée au Developer — tests 5/5 ✓" in html


def test_bouton_refuse_pendant_un_run(etat, monkeypatch):
    from src.agent_form import app
    monkeypatch.setattr(app, "run_en_cours", lambda: True)
    avertissements = []
    monkeypatch.setattr(app.gr, "Warning", lambda m: avertissements.append(m))
    assert app.action_remarque("ignoree|run-1|R1|x", None, "") == (app.gr.update(), app.gr.update())
    assert "Un run tourne" in avertissements[0]


def test_bouton_ignorer_redessine_le_run_choisi(etat, monkeypatch):
    from src.agent_form import app
    valeurs, _ = etat
    monkeypatch.setattr(app, "run_en_cours", lambda: False)
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: dict(valeurs))
    monkeypatch.setattr(app, "vue_run", lambda resultat: "VUE")
    infos = []
    monkeypatch.setattr(app.gr, "Info", lambda m: infos.append(m))
    suivi, choisi = app.action_remarque("ignoree|run-1|R1|faux problème", {"id_run": "autre"}, "run-1")
    assert choisi == "VUE" and suivi == app.gr.update() and "ignorée" in infos[0]
