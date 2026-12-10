"""Types des donnees des modeles SQLAlchemy, sans IA (standards de programmation GENIELab, partie 11).

Signale seulement :
- un montant (prix, tarif, total, solde, montant, cout...) declare en Float : utiliser Numeric ;
- une date et heure declaree en DateTime sans timezone=True.
Lit les colonnes ecrites avec Column(...) ou mapped_column(...). Les tests ne sont pas lus.
"""
import ast
import re
from pathlib import Path

from src.common.schemas import ControleQA

DOSSIERS_IGNORES = {"tests", "__pycache__", ".venv", "venv", ".pytest_cache", "alembic", "migrations"}
NOM_MONTANT = re.compile(r"prix|tarif|total|solde|montant|cout|price|amount|cost|balance|salaire", re.IGNORECASE)
FONCTIONS_COLONNE = {"Column", "mapped_column"}
MAX_DETAILS = 3


def _nom(noeud) -> str:
    if isinstance(noeud, ast.Name):
        return noeud.id
    return noeud.attr if isinstance(noeud, ast.Attribute) else ""


def _type_de_colonne(appel: ast.Call) -> ast.AST | None:
    """Le premier argument de Column(...) qui est un type (Float, DateTime(...)), pas un nom de colonne."""
    for argument in appel.args:
        if not isinstance(argument, ast.Constant):
            return argument
    return None


def _colonnes(arbre) -> list[tuple[str, int, ast.AST]]:
    """(nom de l'attribut, ligne, type) pour chaque « attribut = Column(Type...) » d'une classe."""
    colonnes = []
    for noeud in ast.walk(arbre):
        cible = noeud.targets[0] if isinstance(noeud, ast.Assign) and len(noeud.targets) == 1 else (
            noeud.target if isinstance(noeud, ast.AnnAssign) else None)
        valeur = getattr(noeud, "value", None)
        if (isinstance(cible, ast.Name) and isinstance(valeur, ast.Call)
                and _nom(valeur.func) in FONCTIONS_COLONNE):
            type_colonne = _type_de_colonne(valeur)
            if type_colonne is not None:
                colonnes.append((cible.id, noeud.lineno, type_colonne))
    return colonnes


def _probleme(attribut: str, type_colonne: ast.AST) -> str:
    nom_type = _nom(type_colonne.func if isinstance(type_colonne, ast.Call) else type_colonne)
    if nom_type == "Float" and NOM_MONTANT.search(attribut):
        return f"{attribut} en Float (utiliser Numeric)"
    if nom_type == "DateTime":
        options = type_colonne.keywords if isinstance(type_colonne, ast.Call) else []
        avec_fuseau = any(o.arg == "timezone" and isinstance(o.value, ast.Constant) and o.value.value is True
                          for o in options)
        if not avec_fuseau:
            return f"{attribut} en DateTime sans fuseau (timezone=True)"
    return ""


def controler_types(dossier_backend: str) -> tuple[ControleQA, list[str]]:
    """Renvoie (controle, avertissements)."""
    dossier = Path(dossier_backend)
    fichiers = sorted(f for f in dossier.rglob("*.py")
                      if not DOSSIERS_IGNORES.intersection(f.relative_to(dossier).parts)) if dossier.is_dir() else []
    problemes, n_colonnes = [], 0
    for fichier in fichiers:
        try:
            arbre = ast.parse(fichier.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue  # deja signale par le controle « Erreurs de code »
        for attribut, ligne, type_colonne in _colonnes(arbre):
            n_colonnes += 1
            texte = _probleme(attribut, type_colonne)
            if texte:
                problemes.append(f"{fichier.relative_to(dossier).as_posix()} ligne {ligne} : {texte}")
    detail = (" · ".join(problemes[:MAX_DETAILS]) + (f" (et {len(problemes) - MAX_DETAILS} autre(s))"
                                                      if len(problemes) > MAX_DETAILS else "")) if problemes \
        else f"{n_colonnes} colonne(s) lue(s), montants en Numeric et dates avec fuseau" if n_colonnes \
        else "aucune colonne SQLAlchemy trouvée"
    controle = ControleQA(nom="Types des données", resultat="avertissement" if problemes else "ok", detail=detail)
    return controle, [f"Types des donnees : {p}" for p in problemes]
