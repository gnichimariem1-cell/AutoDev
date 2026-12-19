"""Issue #8 : un agent ne laisse aucun programme tourner dans le conteneur d'AutoDev,
et un port pris ne laisse pas de relais ouvert aux Tests E2E."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from src.common import processus
from src.common.regles import regles_de


def _faux_processus(monkeypatch, table, dossiers):
    """table : {pid: (ppid, commande)} ; dossiers : {pid: dossier de travail}."""
    monkeypatch.setattr(processus, "_processus", lambda: dict(table))
    monkeypatch.setattr(processus, "_dans_autodev",
                        lambda pid: Path(dossiers.get(pid, "/ailleurs")).is_relative_to(Path.cwd()))


def test_orphelin_dans_autodev_retenu_avec_ses_descendants(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _faux_processus(monkeypatch, {
        10: (1, "ancien"),                              # existait avant l'appel
        20: (1, "python3 -m http.server 8080"),         # laisse par l'agent
        21: (20, "fils du serveur"),
        30: (1, "programme du poste"),                  # orphelin, mais hors d'AutoDev
        40: (os.getpid(), "pytest en cours"),           # pas orphelin
    }, {20: tmp_path / "output" / "frontend", 21: tmp_path, 30: "/home/autre"})
    assert processus.processus_laisses({10}) == {20: "python3 -m http.server 8080", 21: "fils du serveur"}


def test_rien_de_laisse_rien_d_arrete(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _faux_processus(monkeypatch, {10: (1, "ancien")}, {10: tmp_path})
    assert processus.nettoyer({10}) == []


def _port_libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ecoute(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="lit /proc")
def test_serveur_lance_en_arriere_plan_est_arrete(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    port = _port_libre()
    commande = ["sh", "-c", f"{sys.executable} -m http.server {port} --bind 127.0.0.1 >/dev/null 2>&1 &"]
    # sans nettoyage : le serveur survit a la commande (c'est le bug)
    subprocess.run(commande, check=True, start_new_session=True)
    for _ in range(50):
        if _ecoute(port):
            break
        time.sleep(0.1)
    orphelins = processus.processus_laisses(set())
    if not any(str(port) in c for c in orphelins.values()):
        processus.nettoyer(set())
        pytest.skip("les orphelins ne sont pas rattaches au processus 1 ici (poste hors conteneur)")
    processus.nettoyer(set())
    assert not _ecoute(port)
    # avec executer_en_groupe : arrete des que la commande est finie
    port = _port_libre()
    commande = ["sh", "-c", f"{sys.executable} -m http.server {port} --bind 127.0.0.1 >/dev/null 2>&1 & sleep 1"]
    processus.executer_en_groupe(commande, check=True)
    time.sleep(0.3)
    assert not _ecoute(port)


def test_relais_deja_ouverts_refermes_si_un_port_est_pris():
    from src.agent_e2e.e2e import demarrer_relais
    libre, pris = _port_libre(), _port_libre()
    with socket.socket() as occupe:
        occupe.bind(("127.0.0.1", pris))
        occupe.listen()
        with pytest.raises(OSError):
            demarrer_relais("192.0.2.1", [libre, pris])
    with socket.socket() as s:  # le premier relais a rendu son port
        s.bind(("127.0.0.1", libre))


@pytest.mark.parametrize("agent", ["frontend", "developer"])
def test_regle_aucun_serveur_en_arriere_plan(agent):
    assert "Ne lance aucun serveur ni programme en arriere-plan" in regles_de(agent)
