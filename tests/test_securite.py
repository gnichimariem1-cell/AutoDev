"""Agent Securite, controles sans IA qui lisent les fichiers (src/agent_securite/securite.py)."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from src.agent_securite import securite


def _projet(tmp_path, fichiers):
    for chemin, texte in fichiers.items():
        f = tmp_path / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")
    return tmp_path


def test_cle_api_ecrite_bloque_et_va_a_l_agent_du_fichier(tmp_path):
    _projet(tmp_path, {"backend/app/config.py": 'CLE = "sk-ant-' + "a" * 30 + '"\n',
                       "frontend/js/app.js": "const k = 'AKIA" + "B" * 16 + "';\n"})
    surs, _, lus = securite.chercher_secrets(str(tmp_path))
    assert lus == 2
    assert {agent for _, agent in surs} == {"Developer", "Frontend"}
    assert "backend/app/config.py ligne 1" in surs[0][0]


def test_mot_de_passe_en_clair_seulement_signale(tmp_path):
    _projet(tmp_path, {"docker-compose.yml": "services:\n  db:\n    environment:\n      POSTGRES_PASSWORD: motdepasse42\n",
                       "backend/app/main.py": 'password = Column(String(255))\nADMIN_PASSWORD = "Admin2024!"\n'})
    surs, mots, _ = securite.chercher_secrets(str(tmp_path))
    assert surs == []
    assert len(mots) == 2 and "main.py ligne 2" in mots[0] and "docker-compose.yml ligne 4" in mots[1]


def test_faux_secrets_env_et_tests_ignores(tmp_path):
    _projet(tmp_path, {".env": "ANTHROPIC_API_KEY=sk-ant-" + "z" * 30 + "\n",
                       ".env.example": "SECRET_KEY=a-changer-en-production\nPOSTGRES_PASSWORD=${POSTGRES_PASSWORD}\n",
                       "backend/tests/test_auth.py": 'password = "MotDePasseTest1"\n',
                       "backend/app/config.py": 'SECRET_KEY = os.environ["SECRET_KEY"]\n'})
    surs, mots, lus = securite.chercher_secrets(str(tmp_path))
    assert surs == [] and mots == []
    assert lus == 2  # .env.example et config.py ; ni .env ni les tests


def test_docker_privilegie_bloque_image_latest_et_base_exposee_signalees(tmp_path):
    _projet(tmp_path, {"backend/Dockerfile": "FROM python:latest\nUSER app\n",
                       "frontend/Dockerfile": "FROM nginx:1.27-alpine\n",
                       "docker-compose.yml": "services:\n  app:\n    build: backend\n    privileged: true\n"
                                             "  db:\n    image: postgres:16\n    ports:\n      - '5432:5432'\n"})
    bloquants, avertissements, lus = securite.controler_docker(str(tmp_path))
    assert lus == 3
    assert bloquants == ["docker-compose.yml : le service app est privilégié (privileged: true)"]
    assert any("python:latest" in a for a in avertissements)
    assert any("db est joignable" in a for a in avertissements)
    assert not any("nginx" in a for a in avertissements)


def test_dependances_sans_pip_audit_non_verifie(tmp_path, monkeypatch):
    _projet(tmp_path, {"requirements.txt": "fastapi\n"})
    monkeypatch.setattr(securite.shutil, "which", lambda nom: None)
    assert securite.analyser_dependances(str(tmp_path))[2:] == (False, "pip-audit absent : non vérifié")


def test_dependances_faille_avec_et_sans_correctif(tmp_path, monkeypatch):
    _projet(tmp_path, {"requirements.txt": "reportlab==3.6.12\n"})
    sortie = {"dependencies": [
        {"name": "reportlab", "version": "3.6.12", "vulns": [{"id": "CVE-2023-33733", "fix_versions": ["3.6.13"]}]},
        {"name": "ecdsa", "version": "0.19.0", "vulns": [{"id": "PYSEC-X", "fix_versions": []}]},
        {"name": "fastapi", "version": "0.115.0", "vulns": []}]}
    monkeypatch.setattr(securite.shutil, "which", lambda nom: "/bin/pip-audit")
    monkeypatch.setattr(securite.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=json.dumps(sortie), returncode=1))
    corrigeables, sans, verifie, _ = securite.analyser_dependances(str(tmp_path))
    assert verifie
    assert corrigeables == ["reportlab 3.6.12 : faille CVE-2023-33733, corrigée en 3.6.13"]
    assert sans == ["ecdsa 0.19.0 : faille PYSEC-X, sans version corrigée pour l'instant"]


def test_dependances_base_injoignable_non_verifie(tmp_path, monkeypatch):
    _projet(tmp_path, {"requirements.txt": "fastapi\n"})
    monkeypatch.setattr(securite.shutil, "which", lambda nom: "/bin/pip-audit")

    def trop_long(*a, **k):
        raise subprocess.TimeoutExpired("pip-audit", 1)
    monkeypatch.setattr(securite.subprocess, "run", trop_long)
    assert securite.analyser_dependances(str(tmp_path))[2] is False


def test_bilan_statique_tableau_et_agents(tmp_path, monkeypatch):
    _projet(tmp_path, {"backend/requirements.txt": "fastapi\n", "backend/app/main.py": "x = 1\n",
                       "backend/Dockerfile": "FROM python:3.11-slim\nUSER app\n",
                       "frontend/js/a.js": "const t = 'ghp_" + "c" * 36 + "';\n",
                       "docker-compose.yml": "services:\n  app:\n    build: backend\n"})
    monkeypatch.setattr(securite, "analyser_bandit", lambda d: ([], [], True))
    monkeypatch.setattr(securite, "analyser_dependances", lambda d: ([], [], False, "pip-audit absent : non vérifié"))
    controles, bloquants, avertissements = securite.controler_securite_statique(
        str(tmp_path / "backend"), str(tmp_path))
    resultats = {c.nom: c.resultat for c in controles}
    assert resultats == {"Failles dans le code Python": "ok", "Bibliothèques à failles connues": "non verifie",
                         "Secrets dans tout le projet": "echec", "Docker bien fermé": "ok", "CORS limité": "ok"}
    assert list(bloquants) == ["Frontend"] and "jeton GitHub" in bloquants["Frontend"][0]


@pytest.mark.skipif(not securite.shutil.which("bandit"), reason="bandit absent")
def test_bandit_reel_trouve_un_mot_de_passe_en_dur(tmp_path):
    _projet(tmp_path, {"backend/app/db.py": "import subprocess\n\ndef lancer(cmd):\n    subprocess.call(cmd, shell=True)\n"})
    controles, bloquants, _ = securite.controler_securite_statique(str(tmp_path / "backend"), str(tmp_path))
    python = next(c for c in controles if c.nom == "Failles dans le code Python")
    assert python.resultat == "echec" and "B602" in python.detail
    assert bloquants["Developer"]
