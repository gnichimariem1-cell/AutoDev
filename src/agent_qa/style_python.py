"""Style, commentaires et erreurs du code Python, avec ruff, sans IA (standards GENIELab, parties 8 a 10).

Quatre lignes du tableau du QA Backend, une par sujet :
- Style Python (PEP 8) : nommage (N8..), lignes de plus de 120 caracteres (E501), tabulations (W191),
  docstrings absentes (D101, D102, D103) -> signale.
- Commentaires : code commente (ERA001), TODO sans ticket (TD003) -> signale.
- Erreurs cachees : except vide (E722), except: pass (S110), except: continue (S112), requests sans
  timeout (S113) -> bloquant, retour au Developer.
- print en production (T201) -> signale.
Les tests (dossier tests/) appartiennent au Test Agent : ils ne sont pas analyses.
Ruff absent ou en erreur : « non verifie », jamais un faux succes.
"""
import json
import shutil
import subprocess
from pathlib import Path

from src.common.schemas import ControleQA

LONGUEUR_MAX_LIGNE = 120
SUJETS = {
    "Style Python (PEP 8)": {"nommage": ("N801", "N802", "N803", "N806", "N815", "N816"),
                             "lignes de plus de 120 caractères": ("E501", "W191"),
                             "docstrings manquantes": ("D101", "D102", "D103")},
    "Commentaires": {"code commenté": ("ERA001",), "TODO sans ticket": ("TD003",)},
    "Erreurs cachées": {"except vide ou silencieux": ("E722", "S110", "S112"),
                        "appel externe sans timeout": ("S113",)},
    "print en production": {"print": ("T201",)},
}
BLOQUANTS = {"Erreurs cachées"}
MAX_DETAILS = 3


def _codes() -> list[str]:
    return [code for familles in SUJETS.values() for codes in familles.values() for code in codes]


def lancer_ruff(dossier: Path) -> list[dict] | None:
    """Problemes trouves par ruff dans le backend (sans les tests), ou None si ruff est absent ou en erreur."""
    ruff = shutil.which("ruff")
    if not ruff or not dossier.is_dir():
        return None
    resultat = subprocess.run(
        [ruff, "check", str(dossier), "--output-format", "json", "--exit-zero", "--no-cache",
         "--extend-exclude", "tests", "--line-length", str(LONGUEUR_MAX_LIGNE), "--select", ",".join(_codes())],
        capture_output=True, text=True)
    try:
        return json.loads(resultat.stdout or "[]")
    except json.JSONDecodeError:
        return None


def _texte(probleme: dict, dossier: Path) -> str:
    try:
        nom = Path(probleme.get("filename", "")).resolve().relative_to(dossier.resolve()).as_posix()
    except ValueError:
        nom = probleme.get("filename", "")
    ligne = (probleme.get("location") or {}).get("row", "?")
    return f"{nom} ligne {ligne} : {probleme.get('message', '')} ({probleme.get('code', '')})"


def _ligne(nom: str, problemes: list[dict], dossier: Path) -> tuple[ControleQA, list[str]]:
    textes, comptes = [], []
    for famille, codes in SUJETS[nom].items():
        trouves = [p for p in problemes if p.get("code") in codes]
        comptes.append(f"{famille} : {len(trouves)}")
        textes += [_texte(p, dossier) for p in trouves]
    bloquant = nom in BLOQUANTS
    resultat = ("echec" if bloquant else "avertissement") if textes else "ok"
    exemples = " · ".join(textes[:MAX_DETAILS])
    detail = " · ".join(comptes) + (f" — {exemples}" if textes else "")
    return ControleQA(nom=nom, resultat=resultat, detail=detail, si_echec="Developer" if bloquant else ""), textes


def controler_style(dossier_backend: str) -> tuple[list[ControleQA], list[str], list[str]]:
    """Renvoie (controles, erreurs bloquantes pour le Developer, avertissements)."""
    dossier = Path(dossier_backend)
    problemes = lancer_ruff(dossier)
    if problemes is None:
        return ([ControleQA(nom=nom, resultat="non verifie", detail="ruff absent : non vérifié",
                            si_echec="Developer" if nom in BLOQUANTS else "") for nom in SUJETS], [], [])
    controles, bloquants, avertissements = [], [], []
    for nom in SUJETS:
        controle, textes = _ligne(nom, problemes, dossier)
        controles.append(controle)
        if nom in BLOQUANTS:
            bloquants += [f"Erreur cachee : {t}" for t in textes]
        else:
            avertissements += [f"{nom} : {t}" for t in textes]
    return controles, bloquants, avertissements
