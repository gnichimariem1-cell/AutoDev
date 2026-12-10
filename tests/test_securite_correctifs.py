"""Correctifs apres le premier essai reel de la pause « a decider »."""
from src.agent_securite import decisions, securite
from src.common.schemas import RapportSecurite, RemarqueSecurite
from tests.sorties import USER_STORIES

US = USER_STORIES.user_stories[0].id


def _r(proposition, confiance="forte"):
    return RemarqueSecurite(id="R1", categorie="A01 · Contrôle d'accès", confiance=confiance, user_story=US,
                            fichier="app/routers/projets.py", ligne=36, probleme="x", proposition=proposition)


def test_forte_mais_conditionnelle_reste_a_decider():
    assert securite.remarque_sure(_r("Utiliser exiger_roles(CHERCHEUR, CHEF) sur POST /reservations."), USER_STORIES)
    assert securite.remarque_sure(_r("Refuser la désactivation (409), ou exiger d'abord le changement de chef."),
                                  USER_STORIES)
    assert not securite.remarque_sure(_r("Si seuls les projets dirigés doivent être visibles, retirer la clause, "
                                         "ou clarifier la règle."), USER_STORIES)
    assert not securite.remarque_sure(_r("Clarifier la règle avec le chef de projet."), USER_STORIES)


def test_ancien_bouton_pendant_la_pause_note_un_choix(tmp_path, monkeypatch):
    from src.agent_form import app
    monkeypatch.setattr(decisions, "DOSSIER_DECISIONS", tmp_path)
    monkeypatch.setattr(app, "en_attente_de_decision", lambda id_run: True)
    monkeypatch.setattr(app, "etat_du_run", lambda id_run: {"id_run": id_run})
    monkeypatch.setattr(app.gr, "Info", lambda m: None)
    corrige = []
    monkeypatch.setattr(decisions, "decider", lambda *a, **k: corrige.append(a))
    app.action_remarque("envoyee|run-1|R1|", {"id_run": "run-1"}, "")
    assert corrige == []  # rien n'est corrige tout de suite
    assert decisions.lire_choix("run-1") == {"R1": {"decision": "envoyee", "note": ""}}


def test_liste_de_relance_toujours_valide(monkeypatch):
    from src.agent_form import app
    monkeypatch.setattr(app, "choix_de_relance", lambda id_run: ["Agent E2E"])
    monkeypatch.setattr(app, "_etape_proposee", lambda choix, resultat: "Sécurité")
    monkeypatch.setattr(app, "run_archive", lambda r: False)
    liste, _ = app.relance_pour("run-1", {"id_run": "run-1", "succes": True,
                                          "rapport_securite": RapportSecurite(succes=True)})
    assert liste["value"] == "Agent E2E" and liste["choices"] == ["Agent E2E"]
