"""Experience sur l'ordre des tests : tests avant le code, apres le code, sans Test Agent."""
from unittest.mock import patch

from src.agent_orchestrateur import experience
from src.agent_orchestrateur.orchestrateur import executer_pipeline, historique_runs
from src.agent_orchestrateur.routage import apres_architect, apres_test_agent, apres_developer
from src.common.schemas import RapportE2E, EssaiE2E
from tests.sorties import BESOIN, QA_OK, QA_KO, E2E_OK, E2E_KO


def _besoin(mode, depart="run-depart"):
    return BESOIN.model_copy(update={"ordre_tests": mode, "experience_de": depart})


# --- Ordre des etapes ---

def test_ordre_normal_inchange():
    etat = {"besoin": BESOIN}
    assert (apres_architect(etat), apres_test_agent(etat), apres_developer(etat)) == \
        ("test_agent", "developer", "qa_backend")


def test_ordre_tests_apres_le_code():
    etat = {"besoin": _besoin("apres")}
    assert (apres_architect(etat), apres_developer(etat), apres_test_agent(etat)) == \
        ("developer", "test_agent", "qa_backend")


def test_ordre_sans_test_agent():
    etat = {"besoin": _besoin("sans")}
    assert (apres_architect(etat), apres_developer(etat)) == ("developer", "qa_backend")


def test_plantage_toujours_vers_echec():
    etat = {"besoin": _besoin("apres"), "erreur": "RuntimeError : boom"}
    assert {apres_architect(etat), apres_test_agent(etat), apres_developer(etat)} == {"abandon"}


# --- Pipeline complet (agents simules) ---

def test_tests_apres_le_code(agents):
    ordre = []
    agents.generer_code.side_effect = lambda *a, **k: ordre.append("developer") or agents.generer_code.return_value
    agents.generer_plan_et_tests.side_effect = (
        lambda *a, **k: ordre.append("test_agent") or agents.generer_plan_et_tests.return_value)

    resultat = executer_pipeline(BESOIN.model_copy(update={"ordre_tests": "apres"}))

    assert resultat["succes"] is True
    assert ordre == ["developer", "test_agent"]
    assert agents.generer_plan_et_tests.call_args.kwargs["code_existe"] is True
    assert agents.generer_code.call_args.kwargs["tests_avant"] is False
    agents.lancer_tests.assert_called()


def test_sans_test_agent(agents):
    resultat = executer_pipeline(BESOIN.model_copy(update={"ordre_tests": "sans"}))

    assert resultat["succes"] is True
    agents.generer_plan_et_tests.assert_not_called()
    agents.lancer_tests.assert_not_called()
    agents.verifier_demarrage.assert_called_once()
    assert agents.generer_code.call_args.kwargs["tests_avant"] is False


def test_sans_test_agent_pas_de_revision_des_tests(agents):
    agents.verifier_demarrage.return_value = QA_KO

    resultat = executer_pipeline(BESOIN.model_copy(update={"ordre_tests": "sans"}))

    assert resultat["succes"] is False and resultat["etape"] == "backend"
    agents.reviser_tests.assert_not_called()


def test_le_run_normal_ecrit_les_tests_avant(agents):
    executer_pipeline(BESOIN)

    assert agents.generer_plan_et_tests.call_args.kwargs["code_existe"] is False
    assert agents.generer_code.call_args.kwargs["tests_avant"] is True


def test_experience_reprend_user_stories_et_architecture(agents):
    depart = executer_pipeline(BESOIN)
    agents.generer_user_stories.reset_mock()
    agents.generer_architecture.reset_mock()

    resultat = executer_pipeline(_besoin("apres", depart["id_run"]))

    assert resultat["succes"] is True
    agents.generer_user_stories.assert_not_called()
    agents.generer_architecture.assert_not_called()
    assert resultat["user_stories"] == depart["user_stories"]
    run = next(r for r in historique_runs() if r["id_run"] == resultat["id_run"])
    assert run["experience_de"] == depart["id_run"] and run["ordre_tests"] == "apres"
    assert run["titre"] == "Todo App · B · tests après le code"


# --- Mesures et defauts trouves a la main ---

def test_besoins_de_l_experience():
    besoins = experience.besoins_de_l_experience(BESOIN.model_copy(update={"relire_user_stories": True}), "run-x")
    assert [b.ordre_tests for b in besoins] == ["avant", "apres", "sans"]
    assert all(b.experience_de == "run-x" and not b.relire_user_stories for b in besoins)


def test_les_champs_de_l_experience_ne_vont_pas_aux_agents():
    from src.common.schemas import CHAMPS_SUIVI_BESOIN
    assert {"ordre_tests", "experience_de"} <= CHAMPS_SUIVI_BESOIN


def test_mesures():
    versions = [{"etape": e, "heure": h} for e, h in [
        ("depart", "2026-12-01 10:00:00"), ("test_agent", "2026-12-01 10:10:00"),
        ("developer", "2026-12-01 10:30:00"), ("qa_backend", "2026-12-01 10:31:00"),
        ("correction_backend", "2026-12-01 10:40:00"), ("qa_backend", "2026-12-01 10:41:00"),
        ("frontend", "2026-12-01 11:00:00"), ("e2e", "2026-12-01 11:52:00")]]
    e2e = RapportE2E(docker_disponible=True, succes=True, total=30, reussis=30,
                     essais=[EssaiE2E(numero=1, reussis=25, total=30)])
    m = experience.mesures({"besoin": BESOIN, "rapport_backend": QA_OK, "rapport_e2e": e2e}, versions, "SUCCES")

    assert m["duree"] == "1 h 52"
    assert m["corrections_e2e"] == 0
    assert m["appels_ia"] == 4  # test_agent, developer, correction_backend, frontend
    assert m["corrections_backend"] == 1
    assert m["e2e_premier_essai"] == "25/30" and m["e2e_fin"] == "30/30"
    assert m["tests_api"] == "5 · 90 %"


def test_mesures_sans_test_agent():
    m = experience.mesures({"besoin": _besoin("sans"), "rapport_backend": QA_OK}, [], "ECHEC")
    assert m["tests_api"] == "—" and m["corrections_backend"] == "—" and m["duree"] == "—"


def test_defauts_gardes_dans_un_fichier(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPERIENCES_JSON", str(tmp_path / "experiences.json"))
    experience.enregistrer_defauts({"run-a": 2, "run-b": 4})
    experience.enregistrer_defauts({"run-b": None, "run-c": 7})
    assert experience.lire_defauts() == {"run-a": 2, "run-c": 7}


# --- Interface ---

def test_barre_d_etapes_sans_test_agent():
    from src.agent_form.app import etats_des_etapes
    etats = dict((libelle, (etat, detail)) for libelle, etat, detail in
                 etats_des_etapes({"besoin": _besoin("sans"), "_en_cours": True, "user_stories": object(), "architecture": object()}))
    assert etats["Test Agent"] == ("attention", "non utilisé")
    assert etats["Developer"][0] == "en_cours"


def test_barre_d_etapes_tests_apres_le_code():
    from src.agent_form.app import etats_des_etapes
    etats = dict((libelle, (etat, detail)) for libelle, etat, detail in
                 etats_des_etapes({"besoin": _besoin("apres"), "_en_cours": True, "user_stories": object(), "architecture": object()}))
    assert etats["Test Agent"] == ("attente", "après le Developer")
    assert etats["Developer"][0] == "en_cours"


def test_onglet_experience(agents, tmp_path, monkeypatch):
    from src.agent_form import app
    monkeypatch.setenv("EXPERIENCES_JSON", str(tmp_path / "experiences.json"))
    depart = executer_pipeline(BESOIN)
    assert depart["id_run"] in [i for _, i in app.departs_possibles()]

    vue, *cases = app.vue_experience(depart["id_run"])
    assert "pas encore lancé" in vue and all(c["interactive"] is False for c in cases)

    ajoutes = []
    with patch.object(app.FILE, "ajouter", side_effect=lambda b: ajoutes.append(b) or
                      type("E", (), {"numero": len(ajoutes)})()):
        message, *_ = app.lancer_l_experience(depart["id_run"])
    assert "3 run(s)" in message
    assert [b.ordre_tests for b in ajoutes] == ["avant", "apres", "sans"]

    fini = executer_pipeline(_besoin("sans", depart["id_run"]))
    vue, *cases = app.vue_experience(depart["id_run"])
    assert "C · sans Test Agent" in vue and "Défauts trouvés à la main" in vue
    assert cases[2]["interactive"] is True
    app.enregistrer_les_defauts(depart["id_run"], None, None, 3)
    assert experience.lire_defauts() == {fini["id_run"]: 3}


def test_duree_sans_les_pauses():
    versions = [{"etape": e, "heure": h} for e, h in [
        ("depart", "2026-12-01 14:00:00"), ("e2e", "2026-12-01 14:44:00"),
        ("correction_e2e", "2026-12-02 12:59:00"), ("e2e", "2026-12-02 13:03:00")]]
    # la limite du compte Claude (pres de 22 h d'attente) n'est pas comptee
    assert experience.duree_sans_pauses(versions) == 48 * 60
    assert experience.mesures({"besoin": BESOIN}, versions)["duree"] == "48 min"
    assert experience.mesures({"besoin": BESOIN}, versions)["corrections_e2e"] == 1


def test_lancer_seulement_c(agents):
    from src.agent_form import app
    depart = executer_pipeline(BESOIN)
    ajoutes = []
    with patch.object(app.FILE, "ajouter", side_effect=lambda b: ajoutes.append(b) or
                      type("E", (), {"numero": len(ajoutes)})()):
        message, *_ = app.lancer_l_experience(depart["id_run"], ["sans"])
        assert "1 run(s)" in message
        aucun, *_ = app.lancer_l_experience(depart["id_run"], [])
    assert [b.ordre_tests for b in ajoutes] == ["sans"]
    assert "Coche au moins" in aucun


def test_sans_test_agent_les_controles_apres_correction_ne_cherchent_pas_de_tests(agents):
    """Run C : apres une correction E2E, on verifie que l'API se charge, sans exiger de tests pytest."""
    agents.executer_tests_e2e.side_effect = [E2E_KO, E2E_OK]

    resultat = executer_pipeline(BESOIN.model_copy(update={"ordre_tests": "sans"}))

    assert resultat["succes"] is True and resultat["rapport_e2e"].succes
    agents.lancer_tests.assert_not_called()
    assert agents.verifier_demarrage.call_count == 2


def test_debut_d_une_experience_dans_run_en_cours(agents, monkeypatch):
    """Avant la premiere etape d'un run de l'experience lance par la file, « Run en cours »
    montre les user stories reprises et la bonne etape, pas « Product Owner en cours »."""
    from src.agent_form import app
    from src.agent_orchestrateur.file_attente import ElementFile, EN_COURS
    depart = executer_pipeline(BESOIN)
    element = ElementFile(numero=6, titre="Todo App · C", statut=EN_COURS,
                          besoin=_besoin("sans", depart["id_run"]).model_dump())
    actif = type("Run", (), {"termine": False, "id_run": "", "evenements": []})()
    monkeypatch.setattr(app, "_run_actif", actif)
    monkeypatch.setattr(app.FILE, "copie", lambda: [element])

    etat = app._etat_pour_le_suivi(None)

    assert etat["user_stories"] == depart["user_stories"]
    etats = {libelle: e for libelle, e, _ in app.etats_des_etapes(etat)}
    assert etats["Product Owner"] == "ok" and etats["Test Agent"] == "attention"
    assert etats["Developer"] == "en_cours"


def test_reprise_par_la_file_garde_les_etapes_faites(agents, monkeypatch):
    from src.agent_form import app
    fait = executer_pipeline(BESOIN)
    actif = type("Run", (), {"termine": False, "id_run": fait["id_run"], "evenements": []})()
    monkeypatch.setattr(app, "_run_actif", actif)

    etat = app._etat_pour_le_suivi(None)

    etats = {libelle: e for libelle, e, _ in app.etats_des_etapes(etat)}
    assert etats["Product Owner"] == "ok" and etats["Developer"] == "ok"


def test_onglet_experience_pendant_que_c_tourne(agents, monkeypatch):
    """Le run C qui tourne s'affiche EN COURS (pas INTERROMPU), meme avant que son id soit connu."""
    from src.agent_form import app
    from src.agent_orchestrateur.file_attente import ElementFile, EN_COURS
    depart = executer_pipeline(BESOIN)
    element = ElementFile(numero=6, titre="Todo App · C", statut=EN_COURS,
                          besoin=_besoin("sans", depart["id_run"]).model_dump())
    monkeypatch.setattr(app, "_run_actif", type("Run", (), {"termine": False, "id_run": "", "evenements": []})())
    monkeypatch.setattr(app.FILE, "copie", lambda: [element])

    vue, *cases = app.vue_experience(depart["id_run"])

    assert "EN COURS · première étape" in vue and "INTERROMPU" not in vue
    assert cases[2]["interactive"] is False


def test_relancer_un_run_de_l_experience_seulement_a_partir_de_ses_etapes(agents):
    """Un run C n'a fait ni Product Owner, ni Architect, ni Test Agent : la liste
    « Relancer a partir de » ne les propose pas (sinon : « Relance impossible »)."""
    from src.agent_form import app
    depart = executer_pipeline(BESOIN)
    c = executer_pipeline(_besoin("sans", depart["id_run"]))

    choix = app.choix_de_relance(c["id_run"])

    assert choix[0] == "Developer" and "Product Owner" not in choix and "Test Agent" not in choix
    assert "Tests E2E" in choix
    assert app.choix_de_relance(depart["id_run"])[0] == "Product Owner"
