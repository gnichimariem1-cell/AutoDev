"""Routes et configuration du backend, sans IA (standards de programmation GENIELab, partie 3).

- Routes sans acces direct a la base : db.query, db.add, db.commit... dans un fichier de routes -> bloquant.
- Connexion injectee : SessionLocal(), create_engine(), sessionmaker() dans un fichier de routes -> bloquant.
- Configuration centralisee : os.getenv / os.environ hors de app/core/ (ou de config.py) -> signale.
Fichier de routes : routes.py, routers.py, ou tout fichier d'un dossier routes/ ou routers/.
Les tests (dossier tests/) appartiennent au Test Agent : ils ne sont pas lus.
"""
import ast
from pathlib import Path

from src.common.schemas import ControleQA

DOSSIERS_IGNORES = {"tests", "__pycache__", ".venv", "venv", ".pytest_cache", "alembic", "migrations"}
NOMS_ROUTES = {"routes.py", "routers.py"}
DOSSIERS_ROUTES = {"routes", "routers"}
NOMS_SESSION = {"db", "session", "sess", "bdd"}
METHODES_BASE = {"query", "add", "add_all", "commit", "execute", "delete", "flush", "refresh", "merge", "scalars",
                 "scalar", "get", "rollback"}
CREATIONS_CONNEXION = {"SessionLocal", "create_engine", "sessionmaker", "Session"}
FICHIERS_CONFIGURATION = {"config.py", "settings.py", "configuration.py"}
MAX_DETAILS = 3


def _fichiers(dossier: Path) -> list[Path]:
    return sorted(f for f in dossier.rglob("*.py")
                  if not DOSSIERS_IGNORES.intersection(f.relative_to(dossier).parts))


def est_fichier_de_routes(fichier: Path) -> bool:
    return fichier.name in NOMS_ROUTES or bool(DOSSIERS_ROUTES.intersection(fichier.parent.parts[-1:]))


def _est_configuration(fichier: Path, dossier: Path) -> bool:
    return "core" in fichier.relative_to(dossier).parts or fichier.name in FICHIERS_CONFIGURATION


def _arbre(fichier: Path):
    try:
        return ast.parse(fichier.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return None  # deja signale par le controle « Erreurs de code »


def _nom_appele(appel: ast.Call) -> str:
    fonction = appel.func
    if isinstance(fonction, ast.Name):
        return fonction.id
    return fonction.attr if isinstance(fonction, ast.Attribute) else ""


def _acces_et_connexions(arbre) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """(ligne, texte) des requetes a la base et des connexions creees dans un fichier de routes."""
    acces, connexions = [], []
    for noeud in ast.walk(arbre):
        if not isinstance(noeud, ast.Call):
            continue
        fonction = noeud.func
        if (isinstance(fonction, ast.Attribute) and fonction.attr in METHODES_BASE
                and isinstance(fonction.value, ast.Name) and fonction.value.id in NOMS_SESSION):
            acces.append((noeud.lineno, f"{fonction.value.id}.{fonction.attr}(...)"))
        elif _nom_appele(noeud) in CREATIONS_CONNEXION:
            connexions.append((noeud.lineno, f"{_nom_appele(noeud)}()"))
    return acces, connexions


def _lectures_environnement(arbre) -> list[tuple[int, str]]:
    lectures = []
    for noeud in ast.walk(arbre):
        if (isinstance(noeud, ast.Attribute) and noeud.attr in ("getenv", "environ")
                and isinstance(noeud.value, ast.Name) and noeud.value.id == "os"):
            lectures.append((noeud.lineno, f"os.{noeud.attr}"))
    return lectures


def _resume(lignes: list[str]) -> str:
    return " · ".join(lignes[:MAX_DETAILS]) + (f" (et {len(lignes) - MAX_DETAILS} autre(s))"
                                                if len(lignes) > MAX_DETAILS else "")


def _service_du(fichier: Path, dossier: Path) -> str:
    domaine = fichier.parent.parent if fichier.parent.name in DOSSIERS_ROUTES else fichier.parent
    return (domaine / "service.py").relative_to(dossier).as_posix()


def controler_routes(dossier_backend: str) -> tuple[list[ControleQA], list[str], list[str]]:
    """Les trois controles de la partie 3. Renvoie (controles, erreurs bloquantes, avertissements)."""
    dossier = Path(dossier_backend)
    fichiers = _fichiers(dossier) if dossier.is_dir() else []
    routes = [f for f in fichiers if est_fichier_de_routes(f)]
    acces, connexions, lectures = [], [], []
    for fichier in fichiers:
        arbre = _arbre(fichier)
        if arbre is None:
            continue
        nom = fichier.relative_to(dossier).as_posix()
        if fichier in routes:
            requetes, creees = _acces_et_connexions(arbre)
            acces += [f"{nom} ligne {n} : {t} : à déplacer dans {_service_du(fichier, dossier)}" for n, t in requetes]
            connexions += [f"{nom} ligne {n} : {t} : utiliser Depends(get_db)" for n, t in creees]
        if not _est_configuration(fichier, dossier):
            lectures += [f"{nom} ligne {n} lit {t} : passer par app/core/config.py"
                         for n, t in _lectures_environnement(arbre)]

    aucun = "aucun fichier de routes"
    controles = [
        ControleQA(nom="Routes sans accès direct à la base", resultat="echec" if acces else "ok",
                   detail=_resume(acces) if acces else f"{len(routes)} fichier(s) de routes, aucune requête à la base"
                   if routes else aucun, si_echec="Developer"),
        ControleQA(nom="Connexion injectée", resultat="echec" if connexions else "ok",
                   detail=_resume(connexions) if connexions else
                   f"{len(routes)} fichier(s) de routes, aucun ne crée sa propre connexion" if routes else aucun,
                   si_echec="Developer"),
        ControleQA(nom="Configuration centralisée", resultat="avertissement" if lectures else "ok",
                   detail=_resume(lectures) if lectures
                   else "variables d'environnement lues seulement dans la configuration"),
    ]
    erreurs = ([f"Route avec acces direct a la base : {e}" for e in acces]
               + [f"Connexion creee dans une route : {e}" for e in connexions])
    return controles, erreurs, [f"Configuration hors de app/core/ : {e}" for e in lectures]
