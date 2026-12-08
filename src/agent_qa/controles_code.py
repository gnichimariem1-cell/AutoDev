"""Controles du code du backend, sans IA, faits par le QA Backend apres pytest.

- Erreurs de code (ruff) : nom non defini, erreur de syntaxe -> bloquant, renvoye au Developer.
- Code inutile (ruff) : les imports inutiles sont retires automatiquement AVANT les tests
  (ruff --fix, correction sure, sans IA) ; une variable inutile reste seulement signalee.
- Securite (bandit) : probleme grave -> bloquant ; moyen -> signale.
- Modules prevus par l'Architect : un fichier .py annonce mais absent -> bloquant.
- Chaque user story a au moins un cas de test -> seulement signale (c'est au Test Agent).
- Taille des fichiers (standards GENIELab) : plus de 500 lignes -> bloquant ; un fichier de tests
  trop long est seulement signale (voir taille_fichiers.py).
- Imports circulaires et frontieres entre domaines (standards GENIELab) -> bloquant
  (voir imports_domaines.py).
- Routes (standards GENIELab) : requete a la base ou connexion creee dans une route -> bloquant ;
  configuration lue hors de app/core/ -> signale (voir routes_backend.py).
- Style, commentaires et erreurs cachees (standards GENIELab, ruff) : except vide ou requests sans
  timeout -> bloquant ; style et commentaires -> signale (voir style_python.py).
- Types des donnees (standards GENIELab) : montant en Float, date sans fuseau -> signale
  (voir types_donnees.py).
Un outil absent (ruff, bandit) donne « non verifie » : jamais un faux succes.
Les tests (dossier tests/) appartiennent au Test Agent : ils ne sont pas analyses.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

from src.agent_qa.imports_domaines import controler_imports
from src.agent_qa.routes_backend import controler_routes
from src.agent_qa.style_python import controler_style
from src.agent_qa.types_donnees import controler_types
from src.agent_qa.taille_fichiers import controler_taille_backend
from src.common.schemas import ControleQA

CODES_BLOQUANTS = ("E9", "F63", "F7", "F82")  # syntaxe, comparaisons invalides, nom non defini
CODES_INUTILES = ("F401", "F841")  # import inutile, variable jamais utilisee
MAX_DETAILS = 3


def _resume(lignes: list[str]) -> str:
    return " · ".join(lignes[:MAX_DETAILS]) + (f" (et {len(lignes) - MAX_DETAILS} autre(s))"
                                                if len(lignes) > MAX_DETAILS else "")


def _relatif(chemin: str, dossier: Path) -> str:
    try:
        return Path(chemin).resolve().relative_to(dossier.resolve()).as_posix()
    except ValueError:
        return chemin


def analyser_ruff(dossier: Path) -> tuple[list[str], list[str], bool]:
    """(erreurs bloquantes, code inutile, ruff present)."""
    ruff = shutil.which("ruff")
    if not ruff:
        return [], [], False
    resultat = subprocess.run(
        [ruff, "check", str(dossier), "--output-format", "json", "--exit-zero", "--no-cache",
         "--extend-exclude", "tests", "--select", ",".join(CODES_BLOQUANTS + CODES_INUTILES)],
        capture_output=True, text=True)
    try:
        problemes = json.loads(resultat.stdout or "[]")
    except json.JSONDecodeError:
        return [], [], False
    bloquants, inutiles = [], []
    for p in problemes:
        code = p.get("code") or ""
        texte = (f"{_relatif(p.get('filename', ''), dossier)} ligne {(p.get('location') or {}).get('row', '?')} : "
                 f"{p.get('message', '')} ({code})")
        (bloquants if code.startswith(CODES_BLOQUANTS) else inutiles).append(texte)
    return bloquants, inutiles, True


def retirer_imports_inutiles(dossier_backend: str) -> list[str]:
    """Avant les tests : ruff retire les imports jamais utilises (correction sure, sans IA).
    Les tests (dossier tests/) et les __init__.py ne sont pas touches. Renvoie la liste
    des imports retires (vide si ruff est absent)."""
    dossier = Path(dossier_backend)
    ruff = shutil.which("ruff")
    if not ruff or not dossier.is_dir():
        return []
    options = ["--no-cache", "--extend-exclude", "tests", "--extend-exclude", "__init__.py", "--select", "F401"]
    avant = subprocess.run([ruff, "check", str(dossier), "--output-format", "json", "--exit-zero", *options],
                           capture_output=True, text=True)
    try:
        imports = json.loads(avant.stdout or "[]")
    except json.JSONDecodeError:
        return []
    if not imports:
        return []
    subprocess.run([ruff, "check", str(dossier), "--fix", "--exit-zero", *options], capture_output=True, text=True)
    nom = re.compile(r"`([^`]+)`")
    return [f"{(nom.search(p.get('message', '')) or [None, '?'])[1]} ({_relatif(p.get('filename', ''), dossier)})"
            for p in imports]


def analyser_bandit(dossier: Path) -> tuple[list[str], list[str], bool]:
    """(problemes graves, problemes moyens, bandit present)."""
    bandit = shutil.which("bandit")
    if not bandit:
        return [], [], False
    resultat = subprocess.run([bandit, "-r", str(dossier), "-f", "json", "-q", "-x", str(dossier / "tests")],
                              capture_output=True, text=True)
    try:
        problemes = json.loads(resultat.stdout or "{}").get("results", [])
    except json.JSONDecodeError:
        return [], [], False
    graves, moyens = [], []
    for p in problemes:
        texte = (f"{_relatif(p.get('filename', ''), dossier)} ligne {p.get('line_number', '?')} : "
                 f"{p.get('issue_text', '')} ({p.get('test_id', '')})")
        if p.get("issue_severity") == "HIGH":
            graves.append(texte)
        elif p.get("issue_severity") == "MEDIUM":
            moyens.append(texte)
    return graves, moyens, True


def modules_prevus(architecture) -> list[str]:
    """Fichiers .py du backend annonces par l'Architect (« app/main.py - point d'entree »)."""
    fichiers = []
    for module in getattr(architecture, "structure_modules", None) or []:
        chemin = re.split(r"\s+-\s+|\s+:\s+|\s+\(|\s", str(module).strip(), maxsplit=1)[0].strip("`'\" ")
        for prefixe in ("output/backend/", "backend/", "./"):
            chemin = chemin.removeprefix(prefixe)
        if chemin.endswith(".py") and not chemin.startswith(("frontend/", "tests/", "e2e/")):
            fichiers.append(chemin)
    return fichiers


def stories_sans_test(user_stories, plan) -> list[str]:
    stories = [us.id for us in getattr(user_stories, "user_stories", None) or []]
    couvertes = {c.user_story for c in getattr(plan, "cas", None) or []}
    return [i for i in stories if i not in couvertes]


def controler_code(dossier_backend: str, architecture=None, user_stories=None, plan=None, retires=None):
    """Les controles du code apres pytest. retires : imports inutiles deja retires avant les
    tests. Renvoie (controles, erreurs bloquantes, avertissements)."""
    dossier = Path(dossier_backend)
    controles, bloquants, avertissements = [], [], []

    erreurs_code, inutiles, ruff_present = analyser_ruff(dossier)
    if not ruff_present:
        controles += [ControleQA(nom="Erreurs de code", resultat="non verifie", detail="ruff absent : non vérifié",
                                 si_echec="Developer"),
                      ControleQA(nom="Code inutile", resultat="non verifie", detail="ruff absent : non vérifié")]
    else:
        controles.append(ControleQA(nom="Erreurs de code", resultat="echec" if erreurs_code else "ok",
                                    detail=_resume(erreurs_code) if erreurs_code
                                    else "ruff : aucun nom non défini, aucune erreur de syntaxe", si_echec="Developer"))
        nettoye = (f"{len(retires)} import(s) inutile(s) retiré(s) automatiquement, avant les tests : "
                   + _resume(retires)) if retires else ""
        detail = " · ".join(x for x in (nettoye, _resume(inutiles)) if x) or "ruff : aucun import ni variable inutile"
        controles.append(ControleQA(nom="Code inutile", resultat="avertissement" if inutiles else "ok",
                                    detail=detail))
        bloquants += [f"Erreur de code : {e}" for e in erreurs_code]
        avertissements += [f"Code inutile : {e}" for e in inutiles]

    graves, moyens, bandit_present = analyser_bandit(dossier)
    if not bandit_present:
        controles.append(ControleQA(nom="Sécurité", resultat="non verifie", detail="bandit absent : non vérifié",
                                    si_echec="Developer"))
    else:
        resultat = "echec" if graves else "avertissement" if moyens else "ok"
        detail = (_resume(graves + moyens) if graves or moyens
                  else "bandit : aucun mot de passe en dur, aucune requête SQL construite à la main")
        controles.append(ControleQA(nom="Sécurité", resultat=resultat, detail=detail, si_echec="Developer"))
        bloquants += [f"Securite (grave) : {e}" for e in graves]
        avertissements += [f"Securite (moyen) : {e}" for e in moyens]

    prevus = modules_prevus(architecture)
    if prevus:
        manquants = [m for m in prevus if not (dossier / m).exists()]
        controles.append(ControleQA(
            nom="Modules prévus par l'Architect", resultat="echec" if manquants else "ok",
            detail=("absent(s) : " + _resume(manquants)) if manquants
            else f"{len(prevus)}/{len(prevus)} fichiers de l'architecture présents", si_echec="Developer"))
        bloquants += [f"Module prevu par l'Architect absent : {m} (a creer)" for m in manquants]

    if plan is not None and getattr(user_stories, "user_stories", None):
        sans_test = stories_sans_test(user_stories, plan)
        controles.append(ControleQA(
            nom="Chaque user story testée", resultat="avertissement" if sans_test else "ok",
            detail=(", ".join(sans_test) + " : aucun cas dans le plan de test") if sans_test
            else f"{len(user_stories.user_stories)} user stories, chacune avec au moins un cas"))
        avertissements += [f"{i} n'a aucun cas dans le plan de test" for i in sans_test]

    taille, longs, tests_longs = controler_taille_backend(dossier_backend)
    controles += taille
    bloquants += longs
    avertissements += tests_longs

    architecture_imports, erreurs_imports = controler_imports(dossier_backend)
    controles += architecture_imports
    bloquants += erreurs_imports

    routes, erreurs_routes, configuration = controler_routes(dossier_backend)
    controles += routes
    bloquants += erreurs_routes
    avertissements += configuration

    style, erreurs_cachees, remarques_style = controler_style(dossier_backend)
    controles += style
    bloquants += erreurs_cachees
    avertissements += remarques_style

    types, remarques_types = controler_types(dossier_backend)
    controles.append(types)
    avertissements += remarques_types
    return controles, bloquants, avertissements
