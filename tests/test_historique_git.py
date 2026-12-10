"""Historique git a cote des versions du code : commit apres chaque version, diff, zip."""
import zipfile

import pytest

from src.agent_orchestrateur import historique_git, instantanes

pytestmark = pytest.mark.skipif(historique_git.shutil.which("git") is None, reason="git absent")


@pytest.fixture(autouse=True)
def _git_actif(monkeypatch):
    monkeypatch.setenv("HISTORIQUE_GIT", "1")


def test_commit_apres_chaque_version_et_changements(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "output"
    (out / "backend").mkdir(parents=True)
    (out / "backend" / "main.py").write_text("print(1)\n")
    (out / ".env").write_text("SECRET=1\n")
    (out / "e2e" / "captures").mkdir(parents=True)
    (out / "e2e" / "captures" / "video.webm").write_bytes(b"x")
    v1 = instantanes.enregistrer(str(out), "run-1", "developer")
    (out / "backend" / "main.py").write_text("print(2)\n")
    v2 = instantanes.enregistrer(str(out), "run-1", "frontend")
    assert v1["git"] and v2["git"] and v1["git"] != v2["git"]
    diff = historique_git.changements("run-1", v2["git"], v1["git"])
    assert "-print(1)" in diff and "+print(2)" in diff
    premier = historique_git.changements("run-1", v1["git"])
    assert "backend/main.py" in premier and ".env" not in premier and "video.webm" not in premier
    assert not (out / ".git").exists()  # le depot est hors de output/


def test_zip_avec_historique(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "output"
    out.mkdir()
    (out / "a.py").write_text("x = 1\n")
    (out / ".env").write_text("SECRET=1\n")
    instantanes.enregistrer(str(out), "run-2", "developer")
    chemin = historique_git.archive("run-2", str(tmp_path))
    noms = zipfile.ZipFile(chemin).namelist()
    assert "run-2/a.py" in noms and any(n.startswith("run-2/.git/") for n in noms)
    assert "run-2/.env" not in noms
    assert historique_git.archive("inconnu", str(tmp_path)) is None


def test_sans_git_rien_ne_casse(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HISTORIQUE_GIT", "0")
    out = tmp_path / "output"
    out.mkdir()
    (out / "a.py").write_text("x = 1\n")
    version = instantanes.enregistrer(str(out), "run-3", "developer")
    assert version["n"] == 1 and version["git"] is None


def test_voir_ce_qui_a_change_dans_l_interface(tmp_path, monkeypatch):
    from src.agent_form import app
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "output"
    out.mkdir()
    (out / "a.py").write_text("x = 1\n")
    instantanes.enregistrer(str(out), "run-4", "developer")
    (out / "a.py").write_text("x = 2\n")
    instantanes.enregistrer(str(out), "run-4", "frontend")
    monkeypatch.setattr(app, "versions_du_code", lambda id_run: list(reversed(instantanes.lire_versions(id_run))))
    html = app.changements_version("run-4", "n° 2 · après Frontend · 10:00 · 1 modifiés")
    assert "+x = 2" in html and "background:#F0FDF4" in html
    assert "Pas d'historique git" in app.changements_version("run-4", "n° 9 · x") or app.changements_version("run-4", "n° 9 · x") == ""
