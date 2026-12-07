"""Taille des fichiers, sans IA (standards de programmation GENIELab, partie 1).

Un fichier de code ne doit pas depasser MAX_LIGNES lignes physiques, lignes vides et
commentaires compris ; une derniere ligne sans saut final compte, un fichier vide compte zero.
Les fichiers generes (bibliotheques minifiees, dependances installees) ne sont pas comptes.
"""
from pathlib import Path

from src.common.schemas import ControleQA

MAX_LIGNES = 500
EXTENSIONS_BACKEND = (".py",)
EXTENSIONS_FRONTEND = (".html", ".css", ".js")
DOSSIERS_IGNORES = {"node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", "dist", "build", "vendor"}
SUFFIXES_GENERES = (".min.js", ".min.css")
MAX_DETAILS = 3


def compter_lignes(fichier: Path) -> int:
    """Nombre de lignes physiques du fichier, comme le standard les compte."""
    texte = fichier.read_text(encoding="utf-8", errors="replace")
    return texte.count("\n") + (1 if texte and not texte.endswith("\n") else 0)


def fichiers_de_code(dossier: Path, extensions: tuple[str, ...]) -> list[Path]:
    """Fichiers de code ecrits par un agent, sans les dossiers et fichiers generes."""
    if not dossier.is_dir():
        return []
    return sorted(f for f in dossier.rglob("*")
                  if f.is_file() and f.suffix in extensions and not f.name.endswith(SUFFIXES_GENERES)
                  and not DOSSIERS_IGNORES.intersection(f.relative_to(dossier).parts))


def trop_longs(fichiers: list[Path], dossier: Path) -> list[tuple[str, int]]:
    """(chemin relatif, nombre de lignes) des fichiers au-dela de MAX_LIGNES, le plus long d'abord."""
    longs = [(f.relative_to(dossier).as_posix(), compter_lignes(f)) for f in fichiers]
    return sorted([(nom, n) for nom, n in longs if n > MAX_LIGNES], key=lambda x: -x[1])


def _detail(longs: list[tuple[str, int]], fichiers: list[Path], dossier: Path) -> str:
    if longs:
        textes = [f"{nom} : {n} lignes ({MAX_LIGNES} au plus)" for nom, n in longs]
        reste = len(fichiers) - len(longs)
        return (" · ".join(textes[:MAX_DETAILS]) + (f" (et {len(textes) - MAX_DETAILS} autre(s))"
                                                    if len(textes) > MAX_DETAILS else "")
                + (f" · {reste} autre(s) fichier(s) sous la limite" if reste else ""))
    if not fichiers:
        return "aucun fichier à compter"
    plus_long = max(fichiers, key=compter_lignes)
    return (f"{len(fichiers)} fichier(s) sous {MAX_LIGNES} lignes · le plus long : "
            f"{plus_long.relative_to(dossier).as_posix()}, {compter_lignes(plus_long)} lignes")


def consigne(nom: str, n: int) -> str:
    """Erreur renvoyee a l'agent qui a ecrit le fichier."""
    return (f"Fichier trop long : {nom} fait {n} lignes ({MAX_LIGNES} au plus). Decoupe-le par responsabilite "
            "en plusieurs fichiers, sans changer son comportement ni creer de fichier vide.")


def controler_taille_backend(dossier_backend: str) -> tuple[list[ControleQA], list[str], list[str]]:
    """Code du backend : bloquant (Developer). Tests : seulement signales (ils sont au Test Agent).
    Renvoie (controles, erreurs bloquantes, avertissements)."""
    dossier = Path(dossier_backend)
    tous = fichiers_de_code(dossier, EXTENSIONS_BACKEND)
    tests = [f for f in tous if f.relative_to(dossier).parts[0] == "tests"]
    code = [f for f in tous if f not in tests]
    longs_code, longs_tests = trop_longs(code, dossier), trop_longs(tests, dossier)
    controles = [ControleQA(nom="Taille des fichiers", resultat="echec" if longs_code else "ok",
                            detail=_detail(longs_code, code, dossier), si_echec="Developer")]
    if tests:
        controles.append(ControleQA(nom="Taille des fichiers de tests",
                                    resultat="avertissement" if longs_tests else "ok",
                                    detail=_detail(longs_tests, tests, dossier)))
    avertissements = [f"Fichier de tests trop long (Test Agent) : {nom} fait {n} lignes ({MAX_LIGNES} au plus)"
                      for nom, n in longs_tests]
    return controles, [consigne(nom, n) for nom, n in longs_code], avertissements


def controler_taille_frontend(dossier_frontend: str) -> tuple[ControleQA, list[str]]:
    """Pages HTML, CSS et JavaScript : bloquant (Frontend). Renvoie (controle, erreurs)."""
    dossier = Path(dossier_frontend)
    fichiers = fichiers_de_code(dossier, EXTENSIONS_FRONTEND)
    longs = trop_longs(fichiers, dossier)
    controle = ControleQA(nom="Taille des fichiers", resultat="echec" if longs else "ok",
                          detail=_detail(longs, fichiers, dossier), si_echec="Frontend")
    return controle, [consigne(nom, n) for nom, n in longs]
