"""Pause « a decider » : s'il reste des remarques de Claude a decider, le run s'arrete apres
la Securite ; tes choix sont appliques, puis le run continue vers l'Agent E2E."""
import pytest

from src.agent_orchestrateur import orchestrateur
from src.agent_orchestrateur.orchestrateur import executer_pipeline, reprendre_pipeline_en_direct, etat_du_run
from src.agent_securite import decisions
from src.common.schemas import ControleQA, RapportSecurite, RemarqueSecurite
from tests.sorties import BESOIN, SECU_OK


def _remarque(rid, fichier="app/routers/jeux_donnees.py"):
    return RemarqueSecurite(id=rid, categorie="A01 · Contrôle d'accès", confiance="moyenne", user_story="US1",
                            fichier=fichier, ligne=23, probleme=f"probleme {rid}")


A_DECIDER = RapportSecurite(succes=True, avertissements=["Revue IA R1", "Revue IA R2"],
                            controles=[ControleQA(nom="Revue OWASP Top 10 (IA)", resultat="avertissement")],
                            remarques=[_remarque("R1"), _remarque("R2", "app/config.py")])


@pytest.fixture
def pause(agents, monkeypatch, tmp_path):
    monkeypatch.setenv("SECURITE_PAUSE", "1")
    monkeypatch.setattr(decisions, "DOSSIER_DECISIONS", tmp_path / "securite")
    agents.controler_securite.side_effect = [A_DECIDER, SECU_OK, SECU_OK]
    etat = executer_pipeline(BESOIN)
    return agents, etat


def test_le_run_s_arrete_apres_la_securite(pause):
    agents, etat = pause
    assert etat["_a_decider"] is True and orchestrateur.en_attente_de_decision(etat["id_run"])
    agents.generer_tests_e2e.assert_not_called()  # l'Agent E2E attend tes choix
    assert etat_du_run(etat["id_run"])["_a_decider"] is True
    run = next(r for r in orchestrateur.historique_runs() if r["id_run"] == etat["id_run"])
    assert run["statut"] == "A DECIDER"


def test_choix_appliques_puis_agent_e2e(pause):
    agents, etat = pause
    orchestrateur.preparer_decision_securite(etat["id_run"], {
        "R1": {"decision": "envoyee", "note": ""}, "R2": {"decision": "ignoree", "note": "casse le https local"}})
    for _, final in reprendre_pipeline_en_direct(etat["id_run"]):
        pass
    assert final["succes"] is True and final["securite_decidee"] is True
    assert "app/routers/jeux_donnees.py ligne 23" in agents.appliquer_corrections.call_args.args[0][0]
    agents.generer_tests_e2e.assert_called_once()
    # la verification apres tes choix ne relit pas (pas de nouvel appel) et garde tes decisions
    assert agents.controler_securite.call_args.kwargs["relire"] is False
    r1, r2 = final["rapport_securite"].remarques
    assert (r1.decision, r2.decision, r2.note_decision) == ("envoyee", "ignoree", "casse le https local")


def test_tout_ignorer_continue_sans_correction(pause):
    agents, etat = pause
    orchestrateur.preparer_decision_securite(etat["id_run"], {})
    for _, final in reprendre_pipeline_en_direct(etat["id_run"]):
        pass
    assert final["succes"] is True
    agents.appliquer_corrections.assert_not_called()
    assert agents.controler_securite.call_count == 1  # aucune correction : directement l'Agent E2E


def test_sans_pause(agents, monkeypatch):
    monkeypatch.setenv("SECURITE_PAUSE", "0")
    agents.controler_securite.side_effect = [A_DECIDER]
    etat = executer_pipeline(BESOIN)
    assert etat["succes"] is True and not etat.get("_a_decider")


def test_choix_dans_l_interface_puis_validation(pause, monkeypatch):
    from src.agent_form import app
    _, etat = pause
    id_run = etat["id_run"]
    resultat = etat_du_run(id_run)
    assert app.statut_du_run(resultat) == "A DECIDER"
    ligne, texte = app.decision_pour(resultat)
    assert ligne["visible"] is True and "2 remarque(s) à décider" in texte
    # un clic note le choix (rien n'est corrige), un second clic sur le meme l'annule
    app.action_remarque(f"choix_envoyee|{id_run}|R1|", resultat, "")
    app.action_remarque(f"choix_ignoree|{id_run}|R2|faux problème", resultat, "")
    assert decisions.lire_choix(id_run) == {"R1": {"decision": "envoyee", "note": ""},
                                            "R2": {"decision": "ignoree", "note": "faux problème"}}
    assert "1 à envoyer · 1 à ignorer · 0 sans choix" in app.decision_pour(resultat)[1]
    html = app.vue_run(resultat)
    assert 'data-remarque-action="choisir-envoyer|' in html and "✓ Envoyer au Developer" in html
    app.action_remarque(f"choix_envoyee|{id_run}|R1|", resultat, "")
    assert "R1" not in decisions.lire_choix(id_run)


def test_bouton_valider_envoie_les_choix_et_reprend(pause, monkeypatch):
    from src.agent_form import app
    _, etat = pause
    id_run = etat["id_run"]
    decisions.choisir(id_run, "R1", "envoyee")
    vus = {}
    monkeypatch.setattr(app, "preparer_decision_securite", lambda i, c: vus.update(id=i, choix=c))
    monkeypatch.setattr(app, "reprendre_pipeline", lambda i, s: iter([("repris", i)]))
    assert list(app.valider_decision_securite(etat_du_run(id_run), None)) == [("repris", id_run)]
    assert vus == {"id": id_run, "choix": {"R1": {"decision": "envoyee", "note": ""}}}
    assert decisions.lire_choix(id_run) == {}  # choix transmis au run, fichier efface
    list(app.valider_decision_securite(etat_du_run(id_run), None, tout_ignorer=True))
    assert set(vus["choix"]) == {"R1", "R2"} and vus["choix"]["R2"]["decision"] == "ignoree"
