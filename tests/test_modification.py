"""« Demander une modification » : faire evoluer un projet deja genere."""
from pathlib import Path

from src.agent_orchestrateur import modification as modif, orchestrateur
from src.agent_orchestrateur.experience import titre_affiche
from src.agent_orchestrateur.orchestrateur import (
    executer_pipeline, executer_pipeline_en_direct, reprendre_pipeline_en_direct, etat_du_run, historique_runs)
from src.common.schemas import SortiePO, UserStory, CasDeTest, ScenarioE2E, SortieTestAgent
from tests.sorties import BESOIN, USER_STORIES, USER_STORIES_MODIFIEES, PLAN_TESTS, PLAN_E2E


def _us(id, titre="t", description="d"):
    return UserStory(id=id, titre=titre, description=description, criteres_acceptation=["c"], priorite="haute")


# --- Comparer les user stories ---

def test_changements_des_user_stories():
    avant = SortiePO(user_stories=[_us("US1"), _us("US2"), _us("US3")])
    apres = SortiePO(user_stories=[_us("US1"), _us("US2", description="autre"), _us("US4")])
    changements = modif.comparer_user_stories(avant, apres)
    assert [(c["id"], c["statut"]) for c in changements] == [
        ("US1", "inchangee"), ("US2", "modifiee"), ("US4", "ajoutee"), ("US3", "supprimee")]
    assert "d" in changements[1]["avant"] and "autre" in changements[1]["apres"]
    assert modif.resume(changements) == "1 ajoutée · 1 modifiée · 1 supprimée · 1 inchangée"
    assert modif.ids_touches(changements) == ["US2", "US4", "US3"]


def test_consigne_aux_agents_seulement_pour_une_modification():
    changements = modif.comparer_user_stories(USER_STORIES, USER_STORIES_MODIFIEES)
    assert modif.bloc_modification({"besoin": BESOIN, "changements_us": changements}) == ""
    besoin = modif.besoin_de_modification(BESOIN, "run-x", "Ajouter l'export PDF", 1)
    texte = modif.bloc_modification({"besoin": besoin, "changements_us": changements}, "output/backend")
    assert "MODIFICATION D'UN PROJET EXISTANT" in texte and "Ajouter l'export PDF" in texte
    assert "US2 AJOUTEE" in texte and "US1 MODIFIEE" in texte and "output/backend/" in texte


def test_besoin_et_titre_de_la_modification():
    besoin = modif.besoin_de_modification(BESOIN, "run-x", "  Ajouter l'export PDF  ", 2)
    assert besoin.modification_de == "run-x" and besoin.demande_modification == "Ajouter l'export PDF"
    assert besoin.relire_user_stories is True and besoin.demande_verifiee is True
    assert titre_affiche(besoin) == "Todo App · modification 2"
    assert modif.numero_suivant("run-x", [{"modification_de": "run-x"}, {"modification_de": "autre"}]) == 2


def test_fusion_des_cas_garde_les_anciens_non_touches():
    anciens = [CasDeTest(id="T01", user_story="US1", scenario="a", methode="GET", route="/", resultat_attendu="x"),
               CasDeTest(id="T02", user_story="US2", scenario="b", methode="GET", route="/", resultat_attendu="x")]
    nouveaux = [CasDeTest(id="T02", user_story="US2", scenario="b2", methode="GET", route="/", resultat_attendu="x"),
                CasDeTest(id="T01", user_story="US3", scenario="c", methode="GET", route="/", resultat_attendu="x")]
    fusion = modif.fusionner_cas(anciens, nouveaux, ["US2", "US3"])
    assert [(c.id, c.scenario) for c in fusion] == [("T01", "a"), ("T02", "b2"), ("T01-m", "c")]


# --- Pipeline ---

def _run_d_origine(agents):
    """Run d'origine dont le Developer ecrit output/backend/main.py (il est archive au debut d'un run)."""
    retour = agents.generer_code.return_value

    def ecrire(*args, **kwargs):
        Path("output/backend").mkdir(parents=True, exist_ok=True)
        Path("output/backend/main.py").write_text("code d'origine", encoding="utf-8")
        return retour
    agents.generer_code.side_effect = ecrire
    origine = executer_pipeline(BESOIN)
    agents.generer_code.side_effect = None
    return origine


def _modification(id_origine, demande="Ajouter l'export PDF des taches"):
    besoin = modif.besoin_de_modification(BESOIN, id_origine, demande, 1)
    for _, etat in executer_pipeline_en_direct(besoin):
        pass
    return etat


def test_modification_repart_du_code_et_s_arrete_pour_approbation(agents):
    origine = _run_d_origine(agents)
    Path("output/backend/main.py").write_text("autre chose", encoding="utf-8")
    agents.generer_user_stories.reset_mock()

    etat = _modification(origine["id_run"])

    assert Path("output/backend/main.py").read_text(encoding="utf-8") == "code d'origine"
    agents.generer_user_stories.assert_not_called()
    assert agents.modifier_user_stories.call_args.args[1] == USER_STORIES
    sauve = etat_du_run(etat["id_run"])
    assert sauve.get("_a_approuver") is True
    assert modif.resume(sauve["changements_us"]) == "1 ajoutée · 1 modifiée"
    agents.generer_architecture.assert_called_once()  # seulement le run d'origine


def test_modification_approuvee_modifie_au_lieu_de_refaire(agents):
    origine = _run_d_origine(agents)
    agents.generer_plan_et_tests.return_value = SortieTestAgent(cas=[CasDeTest(
        id="T02", user_story="US2", scenario="export", methode="GET", route="/pdf", resultat_attendu="pdf")],
        fichiers_tests=["t"])
    agents.generer_tests_e2e.return_value = PLAN_E2E.model_copy(update={"scenarios": [
        ScenarioE2E(id="E03", user_story="US2", description="Exporter en PDF")]})
    etat = _modification(origine["id_run"])
    orchestrateur.preparer_approbation(etat["id_run"])
    for _, etat in reprendre_pipeline_en_direct(etat["id_run"]):
        pass

    assert etat["succes"] is True
    for agent in ("generer_architecture", "generer_plan_et_tests", "generer_code", "generer_frontend",
                  "generer_tests_e2e"):
        assert "MODIFICATION D'UN PROJET EXISTANT" in getattr(agents, agent).call_args.kwargs["modification"], agent
    assert agents.generer_architecture.call_args.kwargs["architecture_actuelle"] == origine["architecture"]
    # Plan : T01 (US1, modifiee) est remplace par les cas ecrits pour US1/US2 ; scenarios E2E fusionnes
    assert [c.id for c in etat["plan_tests"].cas] == ["T02"]
    assert [s.id for s in etat["plan_e2e"].scenarios][-1] == "E03"
    run = next(r for r in historique_runs() if r["id_run"] == etat["id_run"])
    assert run["titre"] == "Todo App · modification 1" and run["modification_de"] == origine["id_run"]
    # Le run d'origine n'a pas change
    assert etat_du_run(origine["id_run"])["user_stories"] == USER_STORIES


def test_run_normal_sans_consigne_de_modification(agents):
    executer_pipeline(BESOIN)
    assert "modification" not in agents.generer_code.call_args.kwargs
    agents.modifier_user_stories.assert_not_called()


# --- Interface ---

def test_bouton_et_demande_depuis_runs_existants(agents, monkeypatch):
    from src.agent_form import app
    origine = _run_d_origine(agents)
    bouton, bloc, _ = app.modification_pour(origine["id_run"])
    assert bouton["visible"] is True and bloc["visible"] is False
    assert app.modification_pour("")[0]["visible"] is False

    bloc, message = app.demander_modification(origine["id_run"], "court")
    assert "Écris ce qui doit changer" in message

    ajoutes = []
    monkeypatch.setattr(app.FILE, "ajouter", lambda b: ajoutes.append(b) or type("E", (), {"numero": 7})())
    bloc, message = app.demander_modification(origine["id_run"], "Ajouter l'export PDF des taches")
    assert bloc["visible"] is False and "Todo App · modification 1" in message and "n° 7" in message
    assert ajoutes[0].modification_de == origine["id_run"]


def test_changements_affiches_sous_le_product_owner(agents):
    from src.agent_form import app
    origine = _run_d_origine(agents)
    etat = etat_du_run(_modification(origine["id_run"])["id_run"])
    vue = app.vue_run(etat)
    assert "Modification : 1 ajoutée · 1 modifiée" in vue
    assert "+ AJOUTÉE" in vue and "~ MODIFIÉE" in vue and "Exporter les taches en PDF" in vue


def test_relecture_compacte_seulement_ce_qui_change():
    avant = SortiePO(user_stories=[UserStory(id="US1", titre="Mes taches", description="liste",
                                             criteres_acceptation=["a", "b"], priorite="haute")])
    apres = SortiePO(user_stories=[
        UserStory(id="US1", titre="Mes taches", description="liste", criteres_acceptation=["a", "b", "c"],
                  priorite="haute"),
        UserStory(id="US2", titre="Export", description="pdf", criteres_acceptation=["x", "y"], priorite="basse")])
    changements = modif.comparer_user_stories(avant, apres)
    assert modif.ecarts(changements[0]) == ([], ["- c"])
    assert modif.en_bref(changements[0]) == "1 critère ajouté"
    assert modif.en_bref(changements[1]) == "basse · 2 critère(s)"

    from src.agent_form import app
    html = app._html_changements(changements, "ajouter c")
    assert "+ - c" not in html and "+ c" in html  # une seule ligne verte pour US1
    assert "Le reste de la user story est inchangé (2 critère(s))" in html
    assert html.count("<details open") == 1  # la premiere user story touchee est ouverte
    assert "tests de US1, US2" in html
