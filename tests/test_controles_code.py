"""QA Backend : controles du code sans IA (ruff, bandit, architecture, user stories)."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.agent_qa import controles_code as cc
from src.common.schemas import CasDeTest, SortieArchitecte, SortieTestAgent
from tests.sorties import USER_STORIES, USER_STORIES_MODIFIEES, QA_OK


def test_modules_prevus_par_l_architect():
    archi = SortieArchitecte(stack_technique=["FastAPI"], justification="...", structure_modules=[
        "app/main.py - point d'entree FastAPI", "backend/app/models.py : modeles", "frontend/index.html - page",
        "app/routes/ (dossier)", "tests/test_main.py - tests", "`app/db.py`"])
    assert cc.modules_prevus(archi) == ["app/main.py", "app/models.py", "app/db.py"]


def test_outils_absents_non_verifie(tmp_path):
    with patch("src.agent_qa.controles_code.shutil.which", return_value=None):
        controles, bloquants, _ = cc.controler_code(str(tmp_path))
    # outils absents : « non verifie » ; la taille des fichiers se compte sans outil
    assert [c.resultat for c in controles] == ["non verifie"] * 3 + ["ok"] * 6 + ["non verifie"] * 4 + ["ok"] \
        and bloquants == []


def test_ruff_bandit_architecture_et_user_stories(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("x = 1\n")
    ruff = [{"code": "F821", "filename": str(tmp_path / "app/main.py"), "location": {"row": 3}, "message": "Undefined name `db`"},
            {"code": "F401", "filename": str(tmp_path / "app/main.py"), "location": {"row": 1}, "message": "`os` imported but unused"}]
    bandit = {"results": [{"issue_severity": "HIGH", "filename": str(tmp_path / "app/main.py"), "line_number": 5,
                           "issue_text": "SQL injection", "test_id": "B608"}]}

    def lancer(commande, **_):
        return MagicMock(stdout=json.dumps(ruff if "ruff" in commande[0] else bandit))
    archi = SortieArchitecte(stack_technique=[], justification="", structure_modules=["app/main.py - x", "app/db.py - y"])
    plan = SortieTestAgent(cas=[CasDeTest(id="T1", user_story="US1", scenario="s", methode="GET", route="/",
                                          resultat_attendu="ok")], fichiers_tests=[])
    with patch("src.agent_qa.controles_code.shutil.which", side_effect=lambda nom: f"/usr/bin/{nom}"), \
            patch("src.agent_qa.controles_code.subprocess.run", side_effect=lancer):
        controles, bloquants, avertissements = cc.controler_code(str(tmp_path), archi, USER_STORIES_MODIFIEES, plan)
    par_nom = {c.nom: c for c in controles}
    assert par_nom["Erreurs de code"].resultat == "echec" and "app/main.py ligne 3" in par_nom["Erreurs de code"].detail
    assert par_nom["Code inutile"].resultat == "avertissement"
    assert par_nom["Sécurité"].resultat == "echec"
    assert par_nom["Modules prévus par l'Architect"].detail == "absent(s) : app/db.py"
    assert par_nom["Chaque user story testée"].resultat == "avertissement"
    assert len(bloquants) == 3 and any("app/db.py" in b for b in bloquants)
    assert "US2 n'a aucun cas dans le plan de test" in avertissements


def test_un_controle_bloquant_renvoie_au_developer(agents):
    from src.agent_orchestrateur.orchestrateur import executer_pipeline_en_direct
    from src.common.schemas import ControleQA
    from tests.sorties import BESOIN
    echec = ([ControleQA(nom="Erreurs de code", resultat="echec", detail="x", si_echec="Developer")],
             ["Erreur de code : app/main.py ligne 3 : Undefined name `db` (F821)"], [])
    ok = ([ControleQA(nom="Erreurs de code", resultat="ok", detail="ruff", si_echec="Developer")], [], [])
    agents.controler_code.side_effect = [echec, ok]
    for _, etat in executer_pipeline_en_direct(BESOIN):
        pass
    assert etat["succes"] is True
    assert "Undefined name" in agents.appliquer_corrections.call_args.args[0][-1]
    assert [c.nom for c in etat["rapport_backend"].controles] == ["Tests pytest et couverture", "Erreurs de code"]


def test_carte_qa_backend_avec_controles():
    from src.agent_form import app
    from src.common.schemas import ControleQA
    rapport = QA_OK.model_copy(update={"controles": [
        ControleQA(nom="Tests pytest et couverture", resultat="ok", detail="t", si_echec="Developer"),
        ControleQA(nom="Code inutile", resultat="avertissement", detail="import inutile")]})
    resultat = {"rapport_backend": rapport}
    assert app._resume_etape("QA Backend", resultat).endswith("· 0 contrôle(s) réussi(s) · 1 avertissement(s)")
    blocs = {titre: html for etape, titre, _, html in app._blocs_par_etape(resultat) if etape == "QA Backend"}
    assert "Contrôles" in blocs and "Résultat de pytest" not in blocs


def test_imports_inutiles_retires_sans_toucher_aux_tests(tmp_path):
    import shutil as sh
    if not sh.which("ruff"):
        import pytest
        pytest.skip("ruff absent")
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "app" / "main.py").write_text("import os\nimport json\n\nprint(json.dumps({}))\n")
    (tmp_path / "app" / "__init__.py").write_text("import os\n")
    (tmp_path / "tests" / "test_a.py").write_text("import os\n")
    retires = cc.retirer_imports_inutiles(str(tmp_path))
    assert retires == ["os (app/main.py)"]
    assert (tmp_path / "app" / "main.py").read_text() == "import json\n\nprint(json.dumps({}))\n"
    assert (tmp_path / "tests" / "test_a.py").read_text() == "import os\n"
    assert (tmp_path / "app" / "__init__.py").read_text() == "import os\n"
    with patch("src.agent_qa.controles_code.shutil.which", return_value=None):
        assert cc.retirer_imports_inutiles(str(tmp_path)) == []


def test_detail_code_inutile_avec_imports_retires(tmp_path):
    with patch("src.agent_qa.controles_code.analyser_ruff", return_value=([], [], True)), \
            patch("src.agent_qa.controles_code.analyser_bandit", return_value=([], [], True)):
        controles, _, _ = cc.controler_code(str(tmp_path), retires=["os (app/main.py)"])
    inutile = next(c for c in controles if c.nom == "Code inutile")
    assert inutile.resultat == "ok" and inutile.detail.startswith("1 import(s) inutile(s) retiré(s) automatiquement")
