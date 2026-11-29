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
    assert app.bouton_arret()["visible"] is False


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
