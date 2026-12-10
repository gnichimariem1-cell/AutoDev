"""Arreter un run apres l'etape en cours : statut INTERROMPU, reprise la ou il s'est
arrete, file d'attente mise en pause, panneau de « Runs existants » a jour."""
from src.agent_form import app
from src.agent_orchestrateur import orchestrateur
from src.agent_orchestrateur.orchestrateur import (
    executer_pipeline_en_direct, reprendre_pipeline_en_direct, etat_du_run, historique_runs, demander_arret,
)
from src.agent_orchestrateur.file_attente import ARRETE_MAIN, EN_ATTENTE
from tests.sorties import BESOIN
from tests.test_file_attente import file_avec, besoin, statuts


def _lancer_et_arreter_apres(noeud_vise):
    evenements = []
    for noeud, etat in executer_pipeline_en_direct(BESOIN):
        evenements.append(noeud)
        if noeud == noeud_vise:
            demander_arret(etat["id_run"])
    return evenements, etat


def test_arret_apres_l_etape_en_cours_puis_reprise(agents):
    evenements, etat = _lancer_et_arreter_apres("architect")
    assert evenements[-2:] == ["architect", "arret"]
    assert etat["_arrete"] == "architect" and etat["_interrompu"] == "test_agent"
    agents.generer_plan_et_tests.assert_not_called()  # l'etape suivante n'a pas demarre
    id_run = etat["id_run"]
    assert etat_du_run(id_run)["_interrompu"] == "test_agent"
    assert historique_runs()[0]["statut"] == "INTERROMPU"
    assert app.statut_du_run(etat) == "INTERROMPU"
    assert "Arrêté à ta demande après « Architect »" in app.message_en_ce_moment(etat)
    assert app.choix_de_relance(id_run)[0] == "La ou il s'est arrete (Test Agent)"

    for _, fin in reprendre_pipeline_en_direct(id_run):
        pass
    assert fin["succes"] is True and "_arrete" not in fin
    agents.generer_user_stories.assert_called_once()  # rien n'est refait
    assert app.statut_du_run(etat_du_run(id_run)) == "SUCCES"


def test_arret_demande_a_la_derniere_etape_ne_change_rien(agents):
    evenements, etat = _lancer_et_arreter_apres("e2e")
    assert "arret" not in evenements and etat["succes"] is True
    assert not orchestrateur.arret_demande(etat["id_run"])


def test_bouton_arret_cache_sans_run():
    assert app.controle_arret(None)[0]["visible"] is False
    assert app.reprise_pour(None)[0]["visible"] is False


def test_barre_marque_l_etape_qui_n_a_pas_demarre():
    etats = dict((libelle, (etat, detail)) for libelle, etat, detail in app.etats_des_etapes(
        {"succes": True, "_interrompu": "po", "id_run": "x"}))
    assert etats["Product Owner"] == ("attention", "arrêt ici")


def test_file_en_pause_apres_un_arret_demande():
    file, lances, repris = file_avec({"A": {"succes": True, "_arrete": "developer", "_interrompu": "qa_backend"},
                                      "B": {"succes": True}})
    file.ajouter(besoin("A"))
    file.ajouter(besoin("B"))
    file.attendre_fin()
    assert statuts(file) == [("A", ARRETE_MAIN), ("B", EN_ATTENTE)]
    assert file.en_pause
    file.reprendre()
    file.attendre_fin()
    assert repris == ["run-A"] and lances == ["A", "B"]


def test_panneau_et_relire_a_jour_apres_approbation_puis_arret(agents):
    """Run choisi pendant qu'il attendait l'approbation, puis approuve et arrete : sans
    nouveau clic, le panneau ne doit plus dire « en attente » ni montrer « Relire »."""
    from src.common.schemas import BesoinUtilisateur
    besoin = BesoinUtilisateur(**{**BESOIN.model_dump(), "relire_user_stories": True})
    for _, etat in executer_pipeline_en_direct(besoin):
        pass
    id_run = etat["id_run"]
    assert "En attente de ton approbation" in app.panneau_pour(id_run)
    assert app.approbation_pour(id_run)["visible"] is True
    orchestrateur.preparer_approbation(id_run)
    for noeud, etat in reprendre_pipeline_en_direct(id_run):
        if noeud == "architect":
            demander_arret(id_run)
    sorties = app.actions_du_run_choisi(id_run, "La ou il s'est arrete (Test Agent)")
    panneau, relire = sorties[-2], sorties[-1]
    assert "En attente" not in panneau and "Test Agent" in panneau
    assert relire["visible"] is False


def test_arret_apres_une_etape_choisie(agents):
    """« S'arreter apres l'etape » : le run continue jusqu'a l'etape choisie, puis s'arrete."""
    evenements = []
    for noeud, etat in executer_pipeline_en_direct(BESOIN):
        evenements.append(noeud)
        if noeud == "po":
            demander_arret(etat["id_run"], apres="developer")
    assert evenements[-2:] == ["developer", "arret"] and "architect" in evenements
    assert etat["_interrompu"] == "qa_backend"
    sorties = app.reprise_pour(etat_du_run(etat["id_run"]))
    assert sorties[0]["visible"] is True and sorties[1]["value"] == "▶ Reprendre à « QA backend »"


def test_barre_d_etapes_cliquable_et_rond_rouge(agents, monkeypatch):
    from types import SimpleNamespace
    resultat = None
    for noeud, etat in executer_pipeline_en_direct(BESOIN):
        if noeud == "architect":
            resultat = dict(etat, _en_cours="test_agent")
            break
    id_run = resultat["id_run"]
    monkeypatch.setattr(app, "_run_actif", SimpleNamespace(id_run=id_run, termine=False, debut=0, debut_etape=0))
    monkeypatch.setattr(app, "run_en_cours", lambda: True)
    barre = app._puces_etapes(resultat)
    assert 'data-point-arret="test_agent"' in barre and 'data-point-arret="frontend"' in barre
    assert 'data-point-arret="architect"' not in barre and 'data-point-arret="e2e"' not in barre
    assert app.ROND_ARRET not in barre
    demander_arret(id_run, apres="frontend")
    barre = app._puces_etapes(resultat)
    assert barre.count(app.ROND_ARRET) == 1
    assert barre.index(app.ROND_ARRET) > barre.index("Frontend</a>") and barre.index(app.ROND_ARRET) < barre.index("QA Frontend</a>")
    # La barre de controle suit : liste a partir de l'etape en cours, bouton « Annuler »
    barre_arret, liste, bouton, _ = app.controle_arret(resultat)
    assert liste["choices"][0] == "Test Agent" and liste["value"] == "Frontend"
    assert bouton["value"] == "✕ Annuler l'arrêt"
    # Clic sur la meme etape : l'arret est retire ; sur une autre : il se deplace
    app.point_d_arret("frontend|1", resultat, "Frontend", None)
    assert not orchestrateur.arret_demande(id_run)
    sorties = app.point_d_arret("qa_backend|2", resultat, "Test Agent", None)
    assert orchestrateur.arret_cible(id_run) == "qa_backend"
    assert sorties[1]["value"] == "QA Backend"  # la liste suit le clic sur la barre
    app.point_d_arret("test_agent|3", resultat, "QA Backend", None)  # l'etape en cours : arret a sa fin
    assert orchestrateur.arret_demande(id_run) and orchestrateur.arret_cible(id_run) is None
    orchestrateur.annuler_arret(id_run)


def test_reprise_annonce_une_etape_de_correction_en_clair(monkeypatch):
    monkeypatch.setattr(app, "point_de_reprise", lambda id_run: type("S", (), {"next": ("correction_frontend",)})())
    assert app.choix_de_relance("run-x")[0] == "La ou il s'est arrete (Correction du frontend)"


def test_arret_avant_une_correction_marque_le_controle():
    etats = {libelle: (etat, detail) for libelle, etat, detail in app.etats_des_etapes(
        {"succes": True, "_interrompu": "correction_frontend", "id_run": "x"})}
    assert etats["QA Frontend"] == ("attention", "arrêt ici")
    assert etats["Dockerization"][1] != "arrêt ici"


def test_liste_d_arret_quand_l_etape_choisie_vient_de_finir(agents, monkeypatch):
    """Arret programme apres l'Agent E2E, qui vient de finir : la liste garde « Agent E2E »
    (sinon Gradio affiche « Agent E2E is not in the list of choices: [] »)."""
    from types import SimpleNamespace
    monkeypatch.setattr(app, "_run_actif", SimpleNamespace(id_run="r-arret", termine=False, debut=0, debut_etape=0))
    monkeypatch.setattr(app, "run_en_cours", lambda: True)
    monkeypatch.setattr(app, "_etapes_ou_arreter", lambda resultat: [])
    demander_arret("r-arret", apres="generation_e2e")
    _, liste, bouton, choix = app.controle_arret({"id_run": "r-arret"})
    assert liste["value"] == "Agent E2E" and liste["choices"] == ["Agent E2E"] == choix
    orchestrateur.annuler_arret("r-arret")


def test_liste_d_arret_accepte_l_etape_qui_vient_de_finir():
    """Le navigateur renvoie encore l'etape qui vient de finir : Gradio ne doit pas la refuser."""
    from pathlib import Path
    source = Path("src/agent_form/app.py").read_text(encoding="utf-8")
    debut = source.index('liste_arret = gr.Dropdown(')
    assert "allow_custom_value=True" in source[debut:source.index(")", debut)]


def test_arret_programme_avec_une_etape_deja_finie(monkeypatch):
    """« Programmer l'arret » avec une etape deja finie : arret apres l'etape en cours."""
    from types import SimpleNamespace
    monkeypatch.setattr(app, "_run_actif", SimpleNamespace(id_run="r-fini", termine=False, debut=0, debut_etape=0))
    monkeypatch.setattr(app, "_etapes_ou_arreter", lambda resultat: ["Frontend", "QA Frontend"])
    app._programmer({"id_run": "r-fini"}, "Test Agent")
    assert orchestrateur.arret_demande("r-fini") and orchestrateur.arret_cible("r-fini") is None
    orchestrateur.annuler_arret("r-fini")
