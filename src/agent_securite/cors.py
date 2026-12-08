"""CORS du backend, sans IA (standards de programmation GENIELab, partie 12).

- allow_origins=["*"] avec allow_credentials=True : bloquant, retour au Developer (un site quelconque
  peut appeler l'API avec les cookies de l'utilisateur).
- allow_origins=["*"] sans identifiants : seulement signale (a limiter aux origines autorisees).
Lit les appels add_middleware(CORSMiddleware, ...) et CORSMiddleware(...). Les tests ne sont pas lus.
"""
import ast
from pathlib import Path

DOSSIERS_IGNORES = {"tests", "__pycache__", ".venv", "venv", ".pytest_cache"}


def _options_cors(appel: ast.Call) -> dict[str, ast.AST] | None:
    """Les options nommees d'un appel CORS, ou None si l'appel ne concerne pas CORSMiddleware."""
    fonction = appel.func
    nom = fonction.attr if isinstance(fonction, ast.Attribute) else getattr(fonction, "id", "")
    premier = appel.args[0] if appel.args else None
    if nom == "CORSMiddleware" or (nom == "add_middleware" and getattr(premier, "id", "") == "CORSMiddleware"):
        return {o.arg: o.value for o in appel.keywords if o.arg}
    return None


def _ouvert_a_tous(valeur: ast.AST | None) -> bool:
    if isinstance(valeur, (ast.List, ast.Tuple, ast.Set)):
        return any(isinstance(e, ast.Constant) and e.value == "*" for e in valeur.elts)
    return isinstance(valeur, ast.Constant) and valeur.value == "*"


def controler_cors(dossier_backend: str) -> tuple[list[str], list[str], bool]:
    """(problemes bloquants, avertissements, CORS trouve) pour tout le backend."""
    dossier = Path(dossier_backend)
    bloquants, avertissements, trouve = [], [], False
    if not dossier.is_dir():
        return bloquants, avertissements, trouve
    for fichier in sorted(dossier.rglob("*.py")):
        if DOSSIERS_IGNORES.intersection(fichier.relative_to(dossier).parts):
            continue
        try:
            arbre = ast.parse(fichier.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for noeud in ast.walk(arbre):
            options = _options_cors(noeud) if isinstance(noeud, ast.Call) else None
            if options is None:
                continue
            trouve = True
            if not _ouvert_a_tous(options.get("allow_origins")):
                continue
            ou = f"{fichier.relative_to(dossier).as_posix()} ligne {noeud.lineno}"
            identifiants = options.get("allow_credentials")
            if isinstance(identifiants, ast.Constant) and identifiants.value is True:
                bloquants.append(f'{ou} : allow_origins=["*"] avec allow_credentials=True')
            else:
                avertissements.append(f'{ou} : allow_origins=["*"] (limiter aux origines autorisées)')
    return bloquants, avertissements, trouve
