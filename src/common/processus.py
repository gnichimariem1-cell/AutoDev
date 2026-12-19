"""Lancer un agent Claude Code sans qu'il laisse de processus derriere lui (issue #8).

Un agent qui a l'outil Bash peut lancer un serveur pour regarder son travail
(ex : `python3 -m http.server 8080` dans output/frontend) et l'oublier. Ce serveur
tourne alors dans le conteneur d'AutoDev et prend un port dont les Tests E2E ont besoin.

`executer_en_groupe` fait comme subprocess.run, puis arrete les processus nes pendant
l'appel et encore vivants une fois l'agent fini. Ceux-ci sont orphelins : rattaches au
processus 1 du conteneur (tini, `init: true` dans docker-compose.yml). On ne touche
qu'a ceux qui travaillent dans le dossier d'AutoDev (output/...), jamais a un autre
programme du poste.
"""
import logging
import os
import signal
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)

PROC = Path("/proc")
DELAI_ARRET = 2.0  # secondes laissees a SIGTERM avant SIGKILL


def _processus() -> dict[int, tuple[int, str]]:
    """{pid: (ppid, commande)} des processus visibles ; vide hors Linux."""
    vus = {}
    if not PROC.is_dir():
        return vus
    for dossier in PROC.iterdir():
        if not dossier.name.isdigit():
            continue
        try:
            etat = (dossier / "stat").read_text()
            ppid = int(etat.rsplit(")", 1)[1].split()[1])
            commande = (dossier / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except (OSError, ValueError, IndexError):
            continue  # processus fini entre-temps
        vus[int(dossier.name)] = (ppid, commande)
    return vus


def _dans_autodev(pid: int) -> bool:
    """Le processus travaille dans le dossier d'AutoDev (ex : output/frontend)."""
    try:
        dossier = Path(os.readlink(PROC / str(pid) / "cwd"))
    except OSError:
        return False
    return dossier == Path.cwd() or Path.cwd() in dossier.parents


def processus_laisses(avant: set[int]) -> dict[int, str]:
    """Processus nes depuis `avant`, orphelins (parent 1) et travaillant dans le dossier
    d'AutoDev, avec leurs descendants : {pid: commande}."""
    moi = os.getpid()
    nouveaux = {pid: v for pid, v in _processus().items() if pid not in avant and pid != moi}
    a_voir = [pid for pid, (ppid, _) in nouveaux.items() if ppid == 1 and _dans_autodev(pid)]
    trouves = set()
    while a_voir:
        pid = a_voir.pop()
        if pid not in trouves:
            trouves.add(pid)
            a_voir += [p for p, (ppid, _) in nouveaux.items() if ppid == pid]
    return {pid: nouveaux[pid][1] for pid in sorted(trouves)}


def _tuer(pids, sig) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def nettoyer(avant: set[int]) -> list[str]:
    """Arrete les processus laisses depuis `avant` ; renvoie leurs commandes (pour le journal)."""
    laisses = processus_laisses(avant)
    if not laisses:
        return []
    _tuer(laisses, signal.SIGTERM)
    fin = time.monotonic() + DELAI_ARRET
    while time.monotonic() < fin and any((PROC / str(p)).exists() for p in laisses):
        time.sleep(0.1)
    _tuer([p for p in laisses if (PROC / str(p)).exists()], signal.SIGKILL)
    commandes = [f"{cmd or '?'} (pid {pid})" for pid, cmd in laisses.items()]
    logger.warning("Processus laisse(s) par l'agent, arrete(s) : %s", " ; ".join(commandes))
    return commandes


def executer_en_groupe(commande: list[str], **options) -> subprocess.CompletedProcess:
    """subprocess.run(commande, **options), puis arret des processus que l'agent a laisses
    (meme en cas de timeout ou d'erreur). L'agent tourne dans sa propre session : un
    Ctrl+C ou un signal envoye a AutoDev ne lui arrive pas directement."""
    avant = set(_processus())
    try:
        return subprocess.run(commande, start_new_session=True, **options)  # noqa: PLW1510
    finally:
        nettoyer(avant)
