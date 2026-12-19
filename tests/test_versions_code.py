"""Versions du code : une version de output/ apres chaque etape, restauration, et rejeu
qui remet d'abord le code tel qu'avant l'etape rejouee."""
from pathlib import Path

from src.agent_form import app
from src.agent_orchestrateur import instantanes
from src.agent_orchestrateur.orchestrateur import (
    executer_pipeline, rejouer_pipeline_en_direct, versions_du_code, restaurer_version,
)
from tests.sorties import BESOIN, SORTIE_DEV


def test_enregistrer_puis_restaurer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    sortie = tmp_path / "output"
    (sortie / "backend").mkdir(parents=True)
    (sortie / "backend" / "main.py").write_text("v1")
    (sortie / ".env").write_text("SECRET=1")
    (sortie / "node_modules").mkdir()
    (sortie / "node_modules" / "lib.js").write_text("x")
    v1 = instantanes.enregistrer("output", "run-a", "developer", checkpoint="c1")
    assert v1["n"] == 1 and v1["ajoutes"] == 1  # ni .env ni node_modules
    (sortie / "backend" / "main.py").write_text("v2")
    (sortie / "backend" / "en_trop.py").write_text("x")
    (sortie / ".env").write_text("SECRET=2")
    v2 = instantanes.enregistrer("output", "run-a", "qa_backend", checkpoint="c2")
    assert (v2["ajoutes"], v2["modifies"]) == (1, 1)
    assert instantanes.resume(v2) == "1 ajoutés, 1 modifiés"

    resultat = instantanes.restaurer("output", "run-a", 1)
    assert resultat == {"reecrits": 1, "effaces": 1}
    assert (sortie / "backend" / "main.py").read_text() == "v1"
    assert not (sortie / "backend" / "en_trop.py").exists()
    assert (sortie / ".env").read_text() == "SECRET=2"  # jamais touche
    assert (sortie / "node_modules" / "lib.js").exists()
    assert instantanes.version_du_checkpoint("run-a", "c2")["n"] == 2
    assert instantanes.version_du_checkpoint("run-a", "inconnu") is None
    # Un meme contenu n'est range qu'une fois
    assert len(list((tmp_path / "checkpoints" / "instantanes" / "objets").rglob("*"))) - 3 <= 3


def _developer_ecrit(contenu):
    def generer_code(*args, **kwargs):
        fichier = Path("output/backend/main.py")
        fichier.parent.mkdir(parents=True, exist_ok=True)
        fichier.write_text(contenu)
        return SORTIE_DEV
    return generer_code


def test_rejeu_remet_le_code_d_avant_l_etape(agents):
    agents.generer_code.side_effect = _developer_ecrit("v1")
    id_run = executer_pipeline(BESOIN)["id_run"]
    assert [v["etape"] for v in reversed(versions_du_code(id_run))][:4] == ["po", "architect", "test_agent", "developer"]
    # Modification a la main apres le run
    Path("output/backend/main.py").write_text("modifie")
    Path("output/backend/en_trop.py").write_text("x")
    for _, fin in rejouer_pipeline_en_direct(id_run, "qa_backend"):
        pass
    assert fin["succes"] is True
    assert Path("output/backend/main.py").read_text() == "v1"
    assert not Path("output/backend/en_trop.py").exists()
    # Le code d'avant le rejeu est garde : on peut y revenir
    avant = next(v for v in versions_du_code(id_run) if v["etape"] == "avant_rejeu")
    restaurer_version(id_run, avant["n"])
    assert Path("output/backend/main.py").read_text() == "modifie"


def test_versions_dans_runs_existants(agents):
    agents.generer_code.side_effect = _developer_ecrit("v1")
    id_run = executer_pipeline(BESOIN)["id_run"]
    bloc, liste, confirmation, _ = app.versions_pour(id_run)
    assert bloc["visible"] is True and confirmation["visible"] is False
    assert liste["value"].startswith("n° ") and "après Tests E2E" in liste["value"]
    developer = next(c for c in liste["choices"] if "après Developer" in c)
    assert "1 ajoutés" in developer
    Path("output/backend/main.py").write_text("modifie")
    confirmation, texte = app.preparer_restauration(developer)
    assert confirmation["visible"] is True and ".env n'est jamais touché" in texte
    liste, confirmation, message = app.confirmer_restauration(id_run, developer)
    assert "Code restauré" in message and Path("output/backend/main.py").read_text() == "v1"
    assert any("avant la restauration" in c for c in liste["choices"])


def test_fichiers_modifies_a_la_main_depuis_la_derniere_version(tmp_path, monkeypatch):
    """Issue #7 : ce qu'une relance va remplacer sans que ce soit le travail d'un agent."""
    monkeypatch.chdir(tmp_path)
    sortie = tmp_path / "output"
    (sortie / "backend").mkdir(parents=True)
    (sortie / "backend" / "main.py").write_text("v1")
    (sortie / "backend" / "garde.py").write_text("g")
    assert instantanes.modifies_a_la_main("output", "run-m") == []  # aucune version
    instantanes.enregistrer("output", "run-m", "developer", checkpoint="c1")
    assert instantanes.modifies_a_la_main("output", "run-m") == []
    (sortie / "backend" / "main.py").write_text("corrige a la main")
    (sortie / "backend" / "nouveau.py").write_text("x")
    (sortie / "backend" / "garde.py").unlink()
    (sortie / ".env").write_text("SECRET=2")  # jamais compte
    assert instantanes.modifies_a_la_main("output", "run-m") == [
        "backend/garde.py", "backend/main.py", "backend/nouveau.py"]
