"""Approbation des user stories : confirmer, refuser, modifier, ajouter."""
from src.agent_form import app
from src.agent_orchestrateur import approbation as appro, orchestrateur
from src.agent_orchestrateur.orchestrateur import (
    executer_pipeline_en_direct, reprendre_pipeline_en_direct, etat_du_run,
)
from src.common.schemas import BesoinUtilisateur, SortiePO, UserStory
from tests.sorties import BESOIN

STORIES = SortiePO(user_stories=[
    UserStory(id="US1", titre="Creer une tache", description="d1", criteres_acceptation=["c1"], priorite="haute"),
    UserStory(id="US2", titre="Supprimer une tache", description="d2", criteres_acceptation=["c2"], priorite="basse"),
])


def test_sans_decision_rien_ne_change():
    d = appro.decisions_vides()
    assert not appro.a_des_changements(d) and appro.precisions(STORIES, d) == ""
    assert appro.appliquer(STORIES, d) == STORIES
    assert appro.resume(STORIES, d) == "2 confirmée(s)"


def test_refuser_modifier_ajouter():
    d = {"refusees": ["US2"], "modifiees": {"US1": {"description": "nouvelle", "criteres": ["n1", "n2"]}},
         "ajoutees": [{"titre": "Exporter", "description": "en PDF", "criteres": ["pdf"], "po": False}]}
    apres = appro.appliquer(STORIES, d)
    assert [us.id for us in apres.user_stories] == ["US1", "US3"]
    assert apres.user_stories[0].description == "nouvelle"
    assert apres.user_stories[0].criteres_acceptation == ["n1", "n2"]
    assert apres.user_stories[1].titre == "Exporter" and apres.user_stories[1].criteres_acceptation == ["pdf"]
    texte = appro.precisions(STORIES, d)
    assert "retirer la user story US2" in texte and "US1 (Creer une tache) devient : nouvelle" in texte
    assert "ajouter la user story US3 « Exporter »" in texte
    assert appro.resume(STORIES, d) == "0 confirmée(s) · 1 modifiée(s) · 1 refusée(s) · 1 ajoutée(s)"
    assert not appro.renvoyer_au_po(d)


def test_ajout_sans_criteres_ou_question_changee_renvoie_au_po():
    d = {**appro.decisions_vides(), "ajoutees": [{"titre": "Archiver", "description": "", "criteres": [], "po": True}]}
    assert appro.renvoyer_au_po(d)
    assert "ecris ses criteres d'acceptation" in appro.precisions(STORIES, d)
    assert appro.renvoyer_au_po(appro.decisions_vides(), "- Une ou plusieurs ? : Plusieurs")
    assert appro.criteres_depuis_texte("- a\n\n* b\n c ") == ["a", "b", "c"]


def _run_a_approuver():
    besoin = BesoinUtilisateur(**{**BESOIN.model_dump(), "relire_user_stories": True})
    for _, etat in executer_pipeline_en_direct(besoin):
        pass
    return etat["id_run"]


def test_changements_appliques_tels_quels_puis_architect(agents):
    id_run = _run_a_approuver()
    avant = etat_du_run(id_run)["user_stories"]
    d = {**appro.decisions_vides(),
         "ajoutees": [{"titre": "Exporter", "description": "en PDF", "criteres": ["pdf"], "po": False}]}
    nouvelles = appro.appliquer(avant, d)
    orchestrateur.preparer_approbation(id_run, appro.precisions(avant, d), user_stories=nouvelles, renvoyer_po=False)
    for _, etat in reprendre_pipeline_en_direct(id_run):
        pass
    assert etat["succes"] is True
    agents.generer_user_stories.assert_called_once()  # le Product Owner n'est pas rappele
    assert agents.generer_architecture.call_args.args[0] == nouvelles
    assert "Precisions apres relecture" in etat["besoin"].description


def test_ajout_a_completer_renvoie_au_product_owner(agents):
    id_run = _run_a_approuver()
    avant = etat_du_run(id_run)["user_stories"]
    d = {**appro.decisions_vides(), "ajoutees": [{"titre": "Archiver", "description": "", "criteres": [], "po": True}]}
    orchestrateur.preparer_approbation(id_run, appro.precisions(avant, d), user_stories=appro.appliquer(avant, d),
                                       renvoyer_po=True)
    for _, etat in reprendre_pipeline_en_direct(id_run):
        pass
    assert agents.generer_user_stories.call_count == 2
    assert "Archiver" in agents.generer_user_stories.call_args.args[0].description
    assert etat_du_run(id_run).get("_a_approuver") is True  # nouvelle relecture


def test_revue_dans_l_interface(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(app, "run_archive", lambda r: False)
    resultat = {"succes": True, "_a_approuver": True, "id_run": "r1",
                "user_stories": SimpleNamespace(user_stories=STORIES.user_stories, questions=[])}
    decisions, liste, resume, _ = app.revue_pour(resultat, None)
    assert 'data-us-action="refuser:US1"' in liste and "2 confirmée(s)" in resume
    decisions = app.action_us("refuser:US2", resultat, decisions)[0]
    assert decisions["refusees"] == ["US2"]
    sorties = app.action_us("modifier:US1", resultat, decisions)
    assert sorties[3]["visible"] is True and sorties[5] == "d1" and sorties[7] == "US1"
    decisions = app.enregistrer_modification_us("US1", "nouvelle", "n1\nn2", resultat, decisions)[0]
    assert decisions["modifiees"]["US1"]["criteres"] == ["n1", "n2"]
    assert app.ajouter_us("", "", "", True, resultat, decisions)[3].startswith("⚠️")
    assert app.ajouter_us("Titre", "", "", False, resultat, decisions)[3].startswith("⚠️")
    decisions = app.ajouter_us("Exporter", "en PDF", "", True, resultat, decisions)[0]
    assert decisions["ajoutees"][0]["po"] is True
    assert app.revue_pour(resultat, decisions)[0] == decisions  # meme run : les decisions restent
    assert app.revue_pour({"succes": True}, decisions)[0] is None


def test_file_un_projet_approuve_ne_reste_pas_a_approuver():
    from src.agent_orchestrateur.file_attente import A_APPROUVER, TERMINE
    from tests.test_file_attente import file_avec, besoin, statuts
    file, _, _ = file_avec({"A": {"succes": True, "_a_approuver": True}})
    file.ajouter(besoin("A"))
    file.attendre_fin()
    assert statuts(file) == [("A", A_APPROUVER)] and file.en_pause
    assert file.approbations_faites(lambda id_run: True) == []
    assert file.approbations_faites(lambda id_run: False) == ["A"]
    assert statuts(file) == [("A", TERMINE)] and file.en_pause  # la file attend « Reprendre la file »
    assert "Reprendre la file" in file.raison_pause


def test_run_en_cours_affiche_le_run_a_approuver(monkeypatch):
    monkeypatch.setattr(app, "run_en_cours", lambda: False)
    monkeypatch.setattr(app, "run_archive", lambda r: False)
    attente = {"_a_approuver": True, "user_stories": STORIES}
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: attente if id_run == "r1" else {})
    # affichage fige sur « EN COURS » (run fini depuis) : il passe au run qui attend
    assert app.suivre_approbation({"id_run": "r1", "_en_cours": "po"})["id_run"] == "r1"
    # un run affiche et fini n'est pas remplace
    assert app.suivre_approbation({"id_run": "r2", "succes": True})["__type__"] == "update"
