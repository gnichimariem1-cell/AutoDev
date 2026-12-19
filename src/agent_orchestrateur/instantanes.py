"""Versions du code : une photo du dossier output/ apres chaque etape.

Chaque fichier est range une seule fois sous son empreinte (sha256) dans
checkpoints/instantanes/objets/ ; chaque run a un index JSON qui liste ses
versions (etape, heure, sauvegarde LangGraph correspondante, fichiers).
- enregistrer() : apres une etape, garde l'etat de output/ ;
- restaurer() : remet output/ tel qu'il etait dans une version.
Jamais touches : .env, le marqueur du run, les caches, les captures et videos
E2E, et les fichiers de plus de 5 Mo (ils ne sont ni gardes ni effaces)."""
import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

DOSSIER_INSTANTANES = Path("checkpoints") / "instantanes"
DOSSIERS_EXCLUS = {"__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", ".git", ".venv",
                   "test-results", "captures", "videos", "htmlcov"}
FICHIERS_EXCLUS = {".env", ".id_run", ".coverage", "rapport_pytest.json", "coverage.json"}
TAILLE_MAX = 5 * 1024 * 1024


def _gardes(dossier: Path):
    """Chemins relatifs (avec des /) des fichiers de dossier a garder dans une version."""
    for chemin in sorted(dossier.rglob("*")):
        relatif = chemin.relative_to(dossier)
        if any(partie in DOSSIERS_EXCLUS for partie in relatif.parts[:-1]):
            continue
        if not chemin.is_file() or chemin.is_symlink() or chemin.name in FICHIERS_EXCLUS:
            continue
        if chemin.suffix in (".pyc", ".webm", ".mp4") or chemin.stat().st_size > TAILLE_MAX:
            continue
        yield relatif.as_posix()


def _empreinte(chemin: Path) -> str:
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def _objet(empreinte: str) -> Path:
    return DOSSIER_INSTANTANES / "objets" / empreinte[:2] / empreinte


def _fichier_index(id_run: str) -> Path:
    return DOSSIER_INSTANTANES / f"{id_run}.json"


def lire_versions(id_run: str) -> list[dict]:
    """Les versions du run, de la plus ancienne a la plus recente (vide si aucune)."""
    fichier = _fichier_index(id_run)
    if not id_run or not fichier.exists():
        return []
    try:
        return json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def enregistrer(dossier: str, id_run: str, etape: str, checkpoint: str | None = None,
                libelle: str | None = None) -> dict | None:
    """Garde l'etat actuel de dossier comme nouvelle version du run. Renvoie la version
    (sans la liste des fichiers), ou None si le dossier n'existe pas."""
    racine = Path(dossier)
    if not id_run or not racine.is_dir():
        return None
    fichiers = {}
    for relatif in _gardes(racine):
        source = racine / relatif
        empreinte = _empreinte(source)
        objet = _objet(empreinte)
        if not objet.exists():
            objet.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, objet)
        fichiers[relatif] = empreinte
    versions = lire_versions(id_run)
    precedents = versions[-1]["fichiers"] if versions else {}
    version = {
        "n": len(versions) + 1,
        "etape": etape,
        "libelle": libelle or etape,
        "heure": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "checkpoint": checkpoint,
        "ajoutes": len(fichiers.keys() - precedents.keys()),
        "modifies": sum(1 for f in fichiers.keys() & precedents.keys() if fichiers[f] != precedents[f]),
        "supprimes": len(precedents.keys() - fichiers.keys()),
        "fichiers": fichiers,
    }
    # git a cote : un commit du meme etat, pour voir ce qui a change (jamais bloquant)
    from src.agent_orchestrateur import historique_git
    version["git"] = historique_git.commit(dossier, id_run, f"n° {version['n']} · {version['libelle']} · {resume(version)}")
    versions.append(version)
    DOSSIER_INSTANTANES.mkdir(parents=True, exist_ok=True)
    temporaire = _fichier_index(id_run).with_suffix(".tmp")
    temporaire.write_text(json.dumps(versions, ensure_ascii=False), encoding="utf-8")
    temporaire.replace(_fichier_index(id_run))
    return {cle: valeur for cle, valeur in version.items() if cle != "fichiers"}


def version_du_checkpoint(id_run: str, checkpoint: str | None) -> dict | None:
    """La version prise juste apres l'etape qui a produit cette sauvegarde LangGraph."""
    if not checkpoint:
        return None
    return next((v for v in reversed(lire_versions(id_run)) if v.get("checkpoint") == checkpoint), None)


def restaurer(dossier: str, id_run: str, numero: int) -> dict:
    """Remet dossier tel qu'il etait dans la version numero : fichiers reecrits si
    differents, fichiers en trop effaces. Renvoie {"reecrits": n, "effaces": n}."""
    version = next((v for v in lire_versions(id_run) if v["n"] == numero), None)
    if version is None:
        raise ValueError(f"Le run '{id_run}' n'a pas de version n° {numero}.")
    racine = Path(dossier)
    racine.mkdir(parents=True, exist_ok=True)
    attendus = version["fichiers"]
    effaces = 0
    for relatif in set(_gardes(racine)) - attendus.keys():
        (racine / relatif).unlink()
        effaces += 1
    reecrits = 0
    for relatif, empreinte in attendus.items():
        cible = racine / relatif
        if cible.exists() and _empreinte(cible) == empreinte:
            continue
        objet = _objet(empreinte)
        if not objet.exists():
            raise ValueError(f"Fichier introuvable dans les versions : {relatif}")
        cible.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(objet, cible)
        reecrits += 1
    return {"reecrits": reecrits, "effaces": effaces}


def modifies_a_la_main(dossier: str, id_run: str) -> list[str]:
    """Fichiers de dossier qui different de la derniere version du run (ajoutes, modifies
    ou supprimes depuis, donc a la main ou par un autre programme) : ce qu'une relance
    va remplacer sans que ce soit le travail d'un agent (issue #7). Vide sans version."""
    versions = lire_versions(id_run)
    racine = Path(dossier)
    if not versions or not racine.is_dir():
        return []
    attendus = versions[-1]["fichiers"]
    actuels = set(_gardes(racine))
    changes = [f for f in actuels if f not in attendus or _empreinte(racine / f) != attendus[f]]
    changes += [f for f in attendus.keys() - actuels]
    return sorted(changes)


def resume(version: dict) -> str:
    """« 23 ajoutés, 2 modifiés » (ou « aucun changement »)."""
    morceaux = [f"{version[cle]} {nom}" for cle, nom in
                (("ajoutes", "ajoutés"), ("modifies", "modifiés"), ("supprimes", "supprimés")) if version.get(cle)]
    return ", ".join(morceaux) or "aucun changement"
