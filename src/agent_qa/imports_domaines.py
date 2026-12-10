"""Imports du backend, sans IA (standards de programmation GENIELab, partie 2).

- Imports circulaires : un fichier qui finit par s'importer lui-meme a travers d'autres -> bloquant.
- Frontieres entre domaines : un domaine (dossier de app/ qui contient un service.py) n'importe
  d'un autre domaine que son service.py ou son schemas.py -> sinon bloquant. app/main.py peut tout
  importer (il assemble les routes) ; app/core/ ne compte pas comme un domaine.
Les tests (dossier tests/) appartiennent au Test Agent : ils ne sont pas lus.
"""
import ast
from pathlib import Path

from src.common.schemas import ControleQA

DOSSIERS_IGNORES = {"tests", "__pycache__", ".venv", "venv", ".pytest_cache", "alembic", "migrations"}
FICHIERS_CONTRAT = ("service.py", "schemas.py", "__init__.py")
DOSSIERS_NON_DOMAINES = {"core", "tests"}
MAX_DETAILS = 3


def _fichiers(dossier: Path) -> list[Path]:
    return sorted(f for f in dossier.rglob("*.py")
                  if not DOSSIERS_IGNORES.intersection(f.relative_to(dossier).parts))


def _module_vers_fichier(module: str, dossier: Path) -> Path | None:
    """app.reservations.service -> app/reservations/service.py (ou __init__.py d'un paquet)."""
    chemin = dossier.joinpath(*module.split("."))
    for candidat in (chemin.with_suffix(".py"), chemin / "__init__.py"):
        if candidat.is_file():
            return candidat
    return None


def _module_de(fichier: Path, dossier: Path) -> list[str]:
    parties = list(fichier.relative_to(dossier).with_suffix("").parts)
    return parties[:-1] if parties[-1] == "__init__" else parties


def _imports_internes(fichier: Path, dossier: Path) -> list[tuple[Path, str]]:
    """(fichier importe, nom du module) pour chaque import qui vise un fichier du backend."""
    try:
        arbre = ast.parse(fichier.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []  # deja signale par le controle « Erreurs de code »
    paquet = _module_de(fichier, dossier)
    if fichier.name != "__init__.py":
        paquet = paquet[:-1]
    cibles = []
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.Import):
            modules = [alias.name for alias in noeud.names]
        elif isinstance(noeud, ast.ImportFrom):
            base = paquet[:len(paquet) - noeud.level + 1] if noeud.level else []
            racine = ".".join(base + ([noeud.module] if noeud.module else []))
            # « from x import y » : le sous-module x.y s'il existe, sinon le module x lui-meme
            sous_modules = [f"{racine}.{a.name}" if racine else a.name for a in noeud.names]
            trouves = [m for m in sous_modules if _module_vers_fichier(m, dossier)]
            modules = trouves or [racine]
        else:
            continue
        for module in modules:
            cible = _module_vers_fichier(module, dossier) if module else None
            if cible and cible != fichier:
                cibles.append((cible, module))
    return cibles


def _graphe(dossier: Path) -> dict[Path, list[tuple[Path, str]]]:
    return {f: _imports_internes(f, dossier) for f in _fichiers(dossier)}


def _cycles(graphe: dict[Path, list[tuple[Path, str]]]) -> list[list[Path]]:
    """Chaque cycle trouve une fois, sous la forme [a, b, ..., a]."""
    cycles, vus = [], set()
    for depart in graphe:
        pile = [(depart, [depart])]
        while pile:
            courant, chemin = pile.pop()
            for suivant, _ in graphe.get(courant, []):
                if suivant == depart:
                    cle = frozenset(chemin)
                    if cle not in vus:
                        vus.add(cle)
                        cycles.append(chemin + [depart])
                elif suivant not in chemin and len(chemin) < 6:
                    pile.append((suivant, chemin + [suivant]))
    return cycles


def _racine_application(dossier: Path) -> Path:
    return dossier / "app" if (dossier / "app").is_dir() else dossier


def domaines(dossier: Path) -> dict[Path, str]:
    """Dossiers de domaine : sous-dossiers de app/ qui ont un service.py (sauf core et tests)."""
    racine = _racine_application(dossier)
    if not racine.is_dir():
        return {}
    return {d: d.name for d in sorted(racine.iterdir())
            if d.is_dir() and d.name not in DOSSIERS_NON_DOMAINES and (d / "service.py").is_file()}


def _domaine_de(fichier: Path, liste: dict[Path, str]) -> Path | None:
    return next((d for d in liste if d in fichier.parents), None)


def frontieres_franchies(graphe, dossier: Path, liste: dict[Path, str]) -> list[str]:
    erreurs = []
    for fichier, cibles in graphe.items():
        source = _domaine_de(fichier, liste)
        if source is None:
            continue  # app/main.py, app/core/ : hors domaine
        for cible, module in cibles:
            autre = _domaine_de(cible, liste)
            if autre and autre != source and cible.name not in FICHIERS_CONTRAT:
                erreurs.append(f"{fichier.relative_to(dossier).as_posix()} importe {module} (prive) : "
                               f"passe par {(autre / 'service.py').relative_to(dossier).as_posix()} "
                               "ou schemas.py")
    return erreurs


def _resume(lignes: list[str]) -> str:
    return " · ".join(lignes[:MAX_DETAILS]) + (f" (et {len(lignes) - MAX_DETAILS} autre(s))"
                                                if len(lignes) > MAX_DETAILS else "")


def controler_imports(dossier_backend: str) -> tuple[list[ControleQA], list[str]]:
    """Les deux controles d'architecture. Renvoie (controles, erreurs bloquantes pour le Developer)."""
    dossier = Path(dossier_backend)
    graphe = _graphe(dossier) if dossier.is_dir() else {}
    cycles = [" → ".join(f.relative_to(dossier).as_posix() for f in c) for c in _cycles(graphe)]
    liste = domaines(dossier)
    franchies = frontieres_franchies(graphe, dossier, liste) if len(liste) >= 2 else []

    controles = [
        ControleQA(nom="Imports circulaires", resultat="echec" if cycles else "ok",
                   detail=_resume(cycles) if cycles else f"{len(graphe)} fichier(s) lus, aucun import circulaire",
                   si_echec="Developer"),
        ControleQA(nom="Frontières entre domaines", resultat="echec" if franchies else "ok",
                   detail=(_resume(franchies) + f" · {len(liste)} domaines") if franchies
                   else f"{len(liste)} domaines, chacun passe par le contrat des autres" if len(liste) >= 2
                   else "pas de dossiers par domaine : rien à vérifier",
                   si_echec="Developer"),
    ]
    erreurs = ([f"Import circulaire : {c} : place la partie commune dans un domaine a part ou dans app/core/"
                for c in cycles]
               + [f"Frontiere entre domaines : {e}" for e in franchies])
    return controles, erreurs
