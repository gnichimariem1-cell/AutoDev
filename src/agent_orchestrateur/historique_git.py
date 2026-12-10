"""Historique git du code genere, A COTE des versions du code (instantanes.py).

Les versions (photos) restent le systeme qui sert a rejouer et restaurer. En plus, apres
chaque version, un commit git est fait dans un depot propre au run, range HORS de
output/ (checkpoints/git/<id_run>) : les agents qui travaillent dans output/ ne le
voient pas. Il sert a voir ce qui a change d'une version a l'autre, et a telecharger le
code avec son historique. Jamais ajoutes : .env, captures, videos, caches.
Si git est absent ou echoue, rien ne casse : le run continue, sans historique git.
HISTORIQUE_GIT=0 (dans le .env) l'arrete completement.
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

DOSSIER_GIT = Path("checkpoints") / "git"
EXCLUS = [".env", ".env.*", "!.env.example", ".id_run", "__pycache__/", "*.pyc", ".pytest_cache/", ".mypy_cache/",
          "node_modules/", ".venv/", "test-results/", "captures/", "videos/", "etapes/", "htmlcov/", "*.webm",
          "*.mp4", ".coverage", "rapport_pytest.json", "coverage.json", ".git/"]
MAX_LIGNES_DIFF = 400


def _depot(id_run: str) -> Path:
    return DOSSIER_GIT / id_run


def _git(id_run: str, dossier: str, *args, verifier=True):
    git = shutil.which("git")
    if not git or not id_run or os.environ.get("HISTORIQUE_GIT", "1") == "0":
        return None
    commande = [git, f"--git-dir={_depot(id_run).resolve()}", f"--work-tree={Path(dossier).resolve()}",
                "-c", "user.name=AutoDev", "-c", "user.email=autodev@local", "-c", "core.autocrlf=false", *args]
    resultat = subprocess.run(commande, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if verifier and resultat.returncode != 0:
        return None
    return resultat


def actif() -> bool:
    return os.environ.get("HISTORIQUE_GIT", "1") != "0" and shutil.which("git") is not None


def commit(dossier: str, id_run: str, message: str) -> str | None:
    """Commit de l'etat actuel de dossier. Renvoie l'identifiant court du commit, ou None."""
    try:
        if not id_run or not Path(dossier).is_dir() or not actif():
            return None
        depot = _depot(id_run)
        if not (depot / "HEAD").exists():
            depot.parent.mkdir(parents=True, exist_ok=True)
            if _git(id_run, dossier, "init", "--quiet") is None:
                return None
        (depot / "info").mkdir(parents=True, exist_ok=True)
        (depot / "info" / "exclude").write_text("\n".join(EXCLUS) + "\n", encoding="utf-8")
        if _git(id_run, dossier, "add", "-A") is None:
            return None
        if _git(id_run, dossier, "commit", "--quiet", "--allow-empty", "-m", message) is None:
            return None
        sha = _git(id_run, dossier, "rev-parse", "--short", "HEAD")
        return sha.stdout.strip() if sha else None
    except OSError:
        return None


def changements(id_run: str, sha: str, sha_avant: str | None = None) -> str:
    """Ce qui a change : resume (fichiers, +/-) puis le detail ligne par ligne (tronque)."""
    if not sha or not (_depot(id_run) / "HEAD").exists():
        return ""
    dossier = tempfile.gettempdir()  # le work-tree n'est pas lu par diff/show entre deux commits
    if sha_avant:
        stat = _git(id_run, dossier, "diff", "--stat", sha_avant, sha)
        detail = _git(id_run, dossier, "diff", sha_avant, sha)
    else:
        stat = _git(id_run, dossier, "show", "--stat", "--format=", sha)
        detail = _git(id_run, dossier, "show", "--format=", sha)
    if stat is None or detail is None:
        return ""
    lignes = detail.stdout.splitlines()
    coupe = (f"\n… ({len(lignes) - MAX_LIGNES_DIFF} lignes de plus : télécharge le code avec son historique git "
             "pour tout voir)") if len(lignes) > MAX_LIGNES_DIFF else ""
    return stat.stdout.strip() + "\n\n" + "\n".join(lignes[:MAX_LIGNES_DIFF]) + coupe


def archive(id_run: str, destination: str) -> str | None:
    """Zip du code (derniere version) avec son historique git (dossier .git). Renvoie le chemin."""
    if not (_depot(id_run) / "HEAD").exists() or not actif():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        copie = Path(tmp) / id_run
        resultat = subprocess.run([shutil.which("git"), "clone", "--quiet", str(_depot(id_run).resolve()), str(copie)],
                                  capture_output=True, text=True)
        if resultat.returncode != 0:
            return None
        base = str(Path(destination) / f"{id_run}_historique_git")
        return shutil.make_archive(base, "zip", root_dir=tmp, base_dir=id_run)
