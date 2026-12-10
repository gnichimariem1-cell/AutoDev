"""Interface et accessibilite des pages, sans IA (standards de programmation GENIELab, partie 5).

Bloquant (retour au Frontend) :
- Balise viewport : chaque page HTML a <meta name="viewport">.
- Un titre h1 par page : exactement un <h1>.
Signale seulement :
- Couleurs dans des variables : couleurs (#abc, rgb(...)) ecrites hors du bloc :root.
- Focus visible : « outline: none » (ou 0) sans aucun style :focus-visible.
- Mouvement reduit : animation ou transition sans @media (prefers-reduced-motion).
Le CSS lu : fichiers .css et blocs <style> des pages. Contraste et clavier : revue humaine.
"""
import re
from pathlib import Path

from src.agent_qa.taille_fichiers import fichiers_de_code
from src.common.schemas import ControleQA

VIEWPORT = re.compile(r"""<meta\b[^>]*name\s*=\s*["']viewport["']""", re.IGNORECASE)
TITRE_H1 = re.compile(r"<h1\b", re.IGNORECASE)
BLOC_STYLE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
COMMENTAIRE_CSS = re.compile(r"/\*.*?\*/", re.DOTALL)
BLOC_ROOT = re.compile(r":root\s*\{[^}]*\}")
COULEUR = re.compile(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(")
FOCUS_SUPPRIME = re.compile(r"outline\s*:\s*(?:none|0)\b")
ANIMATION = re.compile(r"\b(?:animation|transition)\s*:")
MAX_DETAILS = 3


def _resume(lignes: list[str]) -> str:
    return " · ".join(lignes[:MAX_DETAILS]) + (f" (et {len(lignes) - MAX_DETAILS} autre(s))"
                                                if len(lignes) > MAX_DETAILS else "")


def _feuilles_de_style(dossier: Path, pages: list[Path]) -> dict[str, str]:
    """Nom -> CSS sans commentaires : fichiers .css, et blocs <style> des pages."""
    css = {f.relative_to(dossier).as_posix(): f.read_text(encoding="utf-8", errors="replace")
           for f in fichiers_de_code(dossier, (".css",))}
    for page in pages:
        blocs = BLOC_STYLE.findall(page.read_text(encoding="utf-8", errors="replace"))
        if blocs:
            css[page.relative_to(dossier).as_posix()] = "\n".join(blocs)
    return {nom: COMMENTAIRE_CSS.sub(" ", texte) for nom, texte in css.items()}


def _controles_pages(dossier: Path, pages: list[Path]) -> tuple[list[str], list[str]]:
    sans_viewport, titres = [], []
    for page in pages:
        nom = page.relative_to(dossier).as_posix()
        html = page.read_text(encoding="utf-8", errors="replace")
        if not VIEWPORT.search(html):
            sans_viewport.append(f"{nom} n'a pas de balise <meta name=\"viewport\">")
        n_h1 = len(TITRE_H1.findall(html))
        if n_h1 != 1:
            titres.append(f"{nom} : {n_h1} titre(s) <h1> (un seul attendu)")
    return sans_viewport, titres


def _controles_css(css: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    couleurs, focus, mouvement = [], [], []
    tout = "\n".join(css.values())
    for nom, texte in css.items():
        n = len(COULEUR.findall(BLOC_ROOT.sub(" ", texte)))
        if n:
            couleurs.append(f"{nom} : {n} couleur(s) écrite(s) hors de :root")
        trouve = FOCUS_SUPPRIME.search(texte)
        if trouve and ":focus-visible" not in tout:
            focus.append(f"{nom} ligne {texte.count(chr(10), 0, trouve.start()) + 1} : outline supprimé "
                         "sans style :focus-visible")
    if ANIMATION.search(tout) and "prefers-reduced-motion" not in tout:
        mouvement.append("animations ou transitions sans @media (prefers-reduced-motion)")
    return couleurs, focus, mouvement


def controler_interface(dossier_frontend: str) -> tuple[list[ControleQA], list[str], list[str]]:
    """Renvoie (controles, erreurs bloquantes pour le Frontend, avertissements)."""
    dossier = Path(dossier_frontend)
    pages = fichiers_de_code(dossier, (".html",))
    sans_viewport, titres = _controles_pages(dossier, pages)
    css = _feuilles_de_style(dossier, pages)
    couleurs, focus, mouvement = _controles_css(css)
    n = f"{len(pages)} page(s)"

    def ligne(nom, problemes, detail_ok, bloquant):
        resultat = ("echec" if bloquant else "avertissement") if problemes else "ok"
        return ControleQA(nom=nom, resultat=resultat, detail=_resume(problemes) if problemes else detail_ok,
                          si_echec="Frontend" if bloquant else "")

    controles = [
        ligne("Balise viewport", sans_viewport, f"{n}, toutes avec <meta name=\"viewport\">", True),
        ligne("Un titre h1 par page", titres, f"{n}, chacune avec un seul <h1>", True),
        ligne("Couleurs dans des variables", couleurs, "couleurs définies dans :root", False),
        ligne("Focus visible", focus, "aucun focus supprimé sans remplacement", False),
        ligne("Mouvement réduit", mouvement, "pas d'animation, ou prévue pour prefers-reduced-motion", False),
    ]
    return controles, sans_viewport + titres, couleurs + focus + mouvement
