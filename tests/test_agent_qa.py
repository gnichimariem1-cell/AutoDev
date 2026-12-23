import json
import os
from pathlib import Path

import pytest
from unittest.mock import patch, MagicMock
from src.agent_qa.qa import lancer_tests, lancer_tests_frontend

@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_calcule_le_rapport(mock_run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mock_run.side_effect = _faux_pytest(tmp_path, {
        "summary": {"passed": 8, "failed": 1},
        "tests": [{"nodeid": "test_x.py::test_echoue", "outcome": "failed"}],
    }, couverture=87.5)

    rapport = lancer_tests("src")
    assert rapport.tests_passes == 8
    assert rapport.succes is False
    assert rapport.couverture_pct == 87.5



def _faux_pytest(tmp_path, rapport, couverture=50.0):
    """Simule pytest : ecrit les rapports au moment de l'appel (comme le vrai pytest)."""
    def executer(commande, **kwargs):
        if commande[0] == "pytest" or commande[1:3] == ["-m", "pytest"]:
            (tmp_path / "rapport_pytest.json").write_text(json.dumps(rapport))
            (tmp_path / "coverage.json").write_text(
                json.dumps({"totals": {"percent_covered": couverture}}))
        return MagicMock(returncode=0)
    return executer


@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_succes_si_tous_les_tests_passent(mock_run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mock_run.side_effect = _faux_pytest(tmp_path, {
        "summary": {"passed": 5, "total": 5, "collected": 5},
        "tests": [{"nodeid": f"tests/test_api.py::test_{i}", "outcome": "passed"} for i in range(5)],
        "collectors": [],
    })

    rapport = lancer_tests("backend")
    assert rapport.succes is True
    assert rapport.erreurs == []
    env = mock_run.call_args.kwargs["env"]
    assert env["PYTHONPATH"].split(os.pathsep)[0] == str(tmp_path / "backend")


@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_echoue_si_aucun_test(mock_run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mock_run.side_effect = _faux_pytest(tmp_path, {
        "summary": {"total": 0, "collected": 0}, "tests": [], "collectors": [],
    }, couverture=0.0)

    rapport = lancer_tests("backend")
    assert rapport.succes is False
    assert any("Aucun test" in e for e in rapport.erreurs)


@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_echoue_si_erreur_de_collecte(mock_run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mock_run.side_effect = _faux_pytest(tmp_path, {
        "summary": {"passed": 2, "error": 1, "total": 2, "collected": 2},
        "tests": [{"nodeid": "tests/test_a.py::test_ok", "outcome": "passed"}],
        "collectors": [{
            "nodeid": "tests/test_b.py", "outcome": "failed",
            "longrepr": "ModuleNotFoundError: No module named 'app'",
        }],
    })

    rapport = lancer_tests("backend")
    assert rapport.succes is False
    assert any("No module named 'app'" in e for e in rapport.erreurs)


@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_ne_relit_pas_un_ancien_rapport(mock_run, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rapport_pytest.json").write_text(json.dumps({"summary": {"passed": 9}}))
    mock_run.return_value = MagicMock(returncode=4, stdout="", stderr="crash")

    with pytest.raises(RuntimeError, match="rapport_pytest.json manquant"):
        lancer_tests("backend")

def test_lancer_tests_frontend_detecte_index_manquant(tmp_path):
    rapport = lancer_tests_frontend(str(tmp_path))
    assert rapport.succes is False
    assert any("index.html" in e for e in rapport.erreurs)


def test_lancer_tests_frontend_ok_si_index_present(tmp_path):
    (tmp_path / "index.html").write_text(PAGE_OK)
    rapport = lancer_tests_frontend(str(tmp_path))
    assert rapport.succes is True
    assert rapport.erreurs == []


@patch("src.agent_qa.qa.shutil.which", return_value="/usr/bin/node")
@patch("src.agent_qa.qa.subprocess.run")
def test_lancer_tests_frontend_detecte_erreur_syntaxe_js(mock_run, mock_which, tmp_path):
    (tmp_path / "index.html").write_text("<html></html>")
    (tmp_path / "app.js").write_text("const x = ;")
    mock_run.return_value = MagicMock(returncode=1, stderr="SyntaxError: Unexpected token")

    rapport = lancer_tests_frontend(str(tmp_path))
    assert rapport.succes is False
    assert any("SyntaxError" in e for e in rapport.erreurs)


@patch("src.agent_qa.qa.subprocess.run")
def test_erreur_de_collecte_sans_coverage_est_un_echec(mock_run, tmp_path, monkeypatch):
    """pytest interrompu par une erreur de collecte : ECHEC corrigeable, pas PLANTAGE."""
    monkeypatch.chdir(tmp_path)

    def pytest_interrompu(commande, **kwargs):
        if commande[0] == "pytest" or commande[1:3] == ["-m", "pytest"]:
            (tmp_path / "rapport_pytest.json").write_text(json.dumps({
                "summary": {"error": 1, "total": 0, "collected": 0},
                "tests": [],
                "collectors": [{"nodeid": "tests/test_messages.py", "outcome": "failed",
                                "longrepr": "ImportError: cannot import name 'OLLAMA_REPLY'"}],
            }))
        return MagicMock(returncode=2, stdout="Interrupted: 1 error during collection", stderr="")

    mock_run.side_effect = pytest_interrompu
    rapport = lancer_tests("backend")
    assert rapport.succes is False
    assert rapport.couverture_pct == 0.0
    assert any("OLLAMA_REPLY" in e for e in rapport.erreurs)


# --- Controle statique du frontend : liens, labels, pages vides, routes d'API ---

# Page minimale qui respecte les standards GENIELab (viewport, un seul h1) : les tests qui verifient
# autre chose (secrets, routes, tableau) ne sont pas bloques par ces controles.
PAGE_OK = '<meta name="viewport" content="width=device-width, initial-scale=1"><h1>Accueil</h1>'


def _front(tmp_path, pages, js=None):
    for nom, contenu in pages.items():
        (tmp_path / nom).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / nom).write_text(contenu)
    for nom, contenu in (js or {}).items():
        (tmp_path / nom).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / nom).write_text(contenu)
    return str(tmp_path)


@patch("src.agent_qa.qa.shutil.which", return_value=None)
def test_qa_front_liens_casses_et_labels(_, tmp_path):
    dossier = _front(tmp_path, {
        "index.html": '<link rel="stylesheet" href="css/style.css"><script src="js/app.js"></script>'
                      '<a href="detail.html?id=1">Voir</a><a href="https://exemple.org">ext</a>'
                      '<label for="nom">Nom</label><input id="nom">'
                      '<input id="debut" type="date"><label>Fin <input name="fin"></label>'
                      '<input type="hidden" name="t"><select aria-label="Filtre"></select><textarea name="note"></textarea>',
        "vide.html": "  \n",
    }, js={"js/app.js": "console.log('x')"})
    rapport = lancer_tests_frontend(dossier)
    assert rapport.succes is False
    texte = "\n".join(rapport.erreurs)
    assert "css/style.css, fichier introuvable" in texte
    assert "detail.html?id=1, fichier introuvable" in texte
    assert "« debut » n'a pas de label" in texte and "« note » n'a pas de label" in texte
    assert "« nom »" not in texte and "« fin »" not in texte and "Filtre" not in texte
    assert "vide.html est vide" in texte
    assert "exemple.org" not in texte and "js/app.js" not in texte
    assert rapport.avertissements == ["Node absent : la syntaxe JavaScript n'a pas ete verifiee."]


@patch("src.agent_qa.qa.shutil.which", return_value=None)
def test_qa_front_routes_d_api_absentes(_, tmp_path):
    front = tmp_path / "frontend"
    back = tmp_path / "backend"
    _front(front, {"index.html": PAGE_OK}, js={
        "js/api.js": "fetch(`${API_URL}/projects/${id}/compare`); fetch(`${API_URL}/projects/${id}/comparaison`);"
                     "fetch('/api/experiences?page=2'); api.post('/reservations', {})"})
    (back / "app" / "routes").mkdir(parents=True)
    (back / "app" / "routes" / "projets.py").write_text(
        'router = APIRouter(prefix="/projects")\n@router.get("/{projet_id}/comparaison")\ndef c(): ...\n')
    (back / "app" / "main.py").write_text('@app.get("/experiences")\ndef e(): ...\n@app.post("/reservations")\ndef r(): ...\n')
    rapport = lancer_tests_frontend(str(front), str(back))
    assert rapport.succes is True  # un avertissement ne bloque pas
    routes = [a for a in rapport.avertissements if "appelle" in a]
    assert routes == ["js/api.js appelle /projects/${id}/compare : aucune route du backend ne correspond"]


def test_qa_front_sans_backend_pas_d_avertissement_de_route(tmp_path):
    rapport = lancer_tests_frontend(_front(tmp_path, {"index.html": PAGE_OK}), str(tmp_path / "absent"))
    assert rapport.succes is True and not any("appelle" in a for a in rapport.avertissements)


def test_carte_qa_front_affiche_les_avertissements():
    from src.agent_form import app
    from src.common.schemas import RapportQAFrontend
    resultat = {"rapport_frontend": RapportQAFrontend(fichiers_verifies=["index.html"], succes=True,
                                                      avertissements=["js/a.js appelle /x : aucune route"])}
    assert app._resume_etape("QA Frontend", resultat) == "Contrôle statique · 1 fichiers vérifiés · 1 avertissement(s)"
    assert any(titre.startswith("Avertissements") for _, titre, _, _ in app._blocs_par_etape(resultat))
    assert "Avertissements (ne bloquent pas)" in app._section_qa_frontend(resultat)


# --- Tableau « Controles » du QA Frontend, secrets dans le JavaScript ---

@patch("src.agent_qa.qa.shutil.which", return_value=None)
def test_qa_front_tableau_des_controles(_, tmp_path):
    dossier = _front(tmp_path, {"index.html": PAGE_OK + '<script src="js/app.js"></script>'
                                              '<label for="n">N</label><input id="n">'},
                     js={"js/app.js": "const x = 1;"})
    rapport = lancer_tests_frontend(dossier)
    noms = [c.nom for c in rapport.controles]
    assert noms == ["Pages présentes et non vides", "Syntaxe JavaScript", "Liens locaux", "Labels des champs",
                    "Aucun secret dans le JavaScript", "Taille des fichiers", "Appels à l'API regroupés",
                    "Adresse de l'API définie une fois", "Balise viewport", "Un titre h1 par page",
                    "Couleurs dans des variables", "Focus visible", "Mouvement réduit"]
    assert [c.resultat for c in rapport.controles] == ["ok", "non verifie", "ok", "ok", "ok", "ok", "ok", "ok",
                                                       "ok", "ok", "ok", "ok", "ok"]
    assert "1 lien(s)" in rapport.controles[2].detail and "1 champ(s)" in rapport.controles[3].detail


@patch("src.agent_qa.qa.shutil.which", return_value=None)
def test_qa_front_secret_dans_le_javascript_bloque(_, tmp_path):
    dossier = _front(tmp_path, {"index.html": PAGE_OK},
                     js={"js/api.js": "const API_KEY = 'sk-ant-abcdefghijklmnopqrstuvwxyz123';\nfetch('/x')",
                         "js/ok.js": "const password = document.getElementById('mdp').value;"})
    rapport = lancer_tests_frontend(dossier)
    assert rapport.succes is False
    assert rapport.erreurs == ["js/api.js ligne 1 : secret ecrit dans le code (cle, mot de passe ou jeton) : "
                               "le lire depuis l'API, jamais dans le JavaScript"]
    assert "sk-ant" not in rapport.erreurs[0]  # le secret n'est pas recopie
    secret = next(c for c in rapport.controles if c.nom == "Aucun secret dans le JavaScript")
    assert secret.resultat == "echec" and secret.si_echec == "Frontend"


def test_carte_qa_front_avec_controles():
    from src.agent_form import app
    from src.common.schemas import ControleQA, RapportQAFrontend
    resultat = {"rapport_frontend": RapportQAFrontend(fichiers_verifies=["index.html", "a.js"], succes=True, controles=[
        ControleQA(nom="Liens locaux", resultat="ok", detail="3 lien(s)", si_echec="Frontend"),
        ControleQA(nom="Routes de l'API appelées", resultat="avertissement", detail="js/a.js appelle /x")])}
    assert app._resume_etape("QA Frontend", resultat) == ("1 contrôle(s) réussi(s) · 1 avertissement(s) · "
                                                         "2 fichiers lus")
    blocs = {titre: html for _, titre, _, html in app._blocs_par_etape(resultat)}
    assert "bloque → Frontend" in blocs["Contrôles"] and "signalé" in blocs["Contrôles"]
    assert "Fichiers lus" in blocs and "Avertissements (ne bloquent pas le run)" not in blocs


# --- Issue #6 : les dependances du backend genere ne vont jamais dans l'environnement d'AutoDev ---

def _faux_venv(appels):
    """Simule venv, pip et pytest ; cree le dossier de l'environnement comme le vrai venv."""
    def executer(commande, **kwargs):
        appels.append(commande)
        if commande[1:3] == ["-m", "venv"]:
            Path(commande[-1]).mkdir(parents=True, exist_ok=True)
        if commande[1:4] == ["-m", "pip", "install"]:
            # comme un vrai pip : un dossier .dist-info par paquet du requirements.txt
            site = Path(commande[0]).parent.parent / "lib" / "python3.11" / "site-packages"
            for nom in qa_noms(Path(commande[-1]).read_text()):
                (site / f"{nom}-1.0.dist-info").mkdir(parents=True, exist_ok=True)
        return MagicMock(returncode=0, stdout="", stderr="")
    return executer


def qa_noms(texte):
    from src.agent_qa import qa
    return qa._noms_requirements(texte)


@patch("src.agent_qa.qa.subprocess.run")
def test_dependances_installees_dans_un_venv_a_part(mock_run, tmp_path, monkeypatch):
    import sys
    from src.agent_qa import qa
    monkeypatch.setattr(qa, "DOSSIER_VENVS", tmp_path / "venvs")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi==0.110.0\n")
    appels = []
    mock_run.side_effect = _faux_venv(appels)
    python = qa._installer_dependances(str(tmp_path / "backend"), {})
    creation, installation = appels
    assert creation[:3] == [sys.executable, "-m", "venv"] and "--system-site-packages" in creation
    assert installation[0] == python and installation[1:4] == ["-m", "pip", "install"]
    assert python != sys.executable and str(tmp_path / "venvs") in python
    assert not any(c[0] == "pip" or (c[0] == sys.executable and "pip" in c) for c in appels)
    # meme requirements.txt : rien de reinstalle au 2e essai
    appels.clear()
    assert qa._installer_dependances(str(tmp_path / "backend"), {}) == python and appels == []
    # requirements.txt change : nouvel environnement
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi==0.111.0\n")
    assert qa._installer_dependances(str(tmp_path / "backend"), {}) != python


@patch("src.agent_qa.qa.subprocess.run")
def test_pytest_lance_avec_le_python_du_venv(mock_run, tmp_path, monkeypatch):
    from src.agent_qa import qa
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(qa, "DOSSIER_VENVS", tmp_path / "venvs")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi\n")
    appels = []
    faux_venv, faux_pytest = _faux_venv(appels), _faux_pytest(tmp_path, {
        "summary": {"passed": 1, "total": 1, "collected": 1}, "tests": [], "collectors": []})
    mock_run.side_effect = lambda c, **k: (faux_venv(c, **k), faux_pytest(c, **k))[1]
    qa.lancer_tests(str(tmp_path / "backend"))
    pytest_appel = appels[-1]
    assert pytest_appel[1:3] == ["-m", "pytest"] and str(tmp_path / "venvs") in pytest_appel[0]


def test_echec_d_installation_nomme_le_fichier(tmp_path, monkeypatch):
    from src.agent_qa import qa
    monkeypatch.setattr(qa, "DOSSIER_VENVS", tmp_path / "venvs")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "requirements.txt").write_text("x\n")
    with patch("src.agent_qa.qa.subprocess.run", return_value=MagicMock(returncode=1, stdout="", stderr="boom")):
        with pytest.raises(RuntimeError, match="requirements.txt"):
            qa._installer_dependances(str(tmp_path / "backend"), {})


@patch("src.agent_qa.qa.subprocess.run")
def test_venv_marque_installe_mais_vide_est_refait(mock_run, tmp_path, monkeypatch):
    """Issue #11 : un environnement avec son marqueur .installe mais sans les paquets est recree,
    et les paquets s'installent chez lui meme quand le systeme les a deja (--ignore-installed)."""
    from src.agent_qa import qa
    monkeypatch.setattr(qa, "DOSSIER_VENVS", tmp_path / "venvs")
    (tmp_path / "backend").mkdir()
    requirements = tmp_path / "backend" / "requirements.txt"
    requirements.write_text("fastapi==0.110.0\nSQLAlchemy>=2.0  # base\npytest>=8.0\n")
    appels = []
    mock_run.side_effect = _faux_venv(appels)
    python = qa._installer_dependances(str(tmp_path / "backend"), {})
    assert "--ignore-installed" in appels[1] and len(appels) == 2
    # le venv perd ses paquets (autre image, dossier abime) mais garde .installe
    venv = Path(python).parent.parent
    import shutil
    shutil.rmtree(venv / "lib")
    assert (venv / ".installe").exists()
    appels.clear()
    assert qa._installer_dependances(str(tmp_path / "backend"), {}) == python
    assert [c[1:3] for c in appels] == [["-m", "venv"], ["-m", "pip"]]
    # complet de nouveau : plus rien a refaire
    appels.clear()
    qa._installer_dependances(str(tmp_path / "backend"), {})
    assert appels == []


def test_noms_du_requirements_txt():
    from src.agent_qa import qa
    texte = "# commentaire\nfastapi==0.167.0\nSQLAlchemy[asyncio]>=2.0 ; python_version > '3.9'\n-r autre.txt\npython_multipart\n"
    assert qa._noms_requirements(texte) == {"fastapi", "sqlalchemy", "python-multipart"}
