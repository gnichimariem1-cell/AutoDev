"""Appels a l'API du frontend, sans IA (standards de programmation GENIELab, partie 4).

- Appels a l'API regroupes : fetch, axios ou XMLHttpRequest hors d'un dossier api/ (ou d'un fichier
  api.js unique) -> bloquant (Frontend).
- Adresse de l'API definie une fois : la meme adresse (http://hote:port) ou une constante API_URL
  ecrite dans plusieurs fichiers -> seulement signale.
Les fichiers generes (bibliotheques minifiees, node_modules) ne sont pas lus.
"""
import re
from pathlib import Path

from src.agent_qa.taille_fichiers import fichiers_de_code
from src.common.schemas import ControleQA

DOSSIER_API = "api"
FICHIER_API = "api.js"  # un seul fichier qui regroupe tous les appels convient aussi
APPEL_API = re.compile(r"\bfetch\s*\(|\baxios\s*[.(]|\bnew\s+XMLHttpRequest\b")
ADRESSE = re.compile(r"""[`'"](https?://[^/`'"\s]+:\d+)""")
CONSTANTE_ADRESSE = re.compile(r"\b(?:const|let|var)\s+(API_URL|API_BASE|API_BASE_URL|BASE_URL)\b")
COMMENTAIRE = re.compile(r"(?<!:)//[^\n]*|/\*.*?\*/", re.DOTALL)  # (?<!:) : garder http://
MAX_DETAILS = 3


def _sans_commentaires(texte: str) -> str:
    """Remplace les commentaires par des espaces, en gardant les sauts de ligne (numeros de ligne justes)."""
    return COMMENTAIRE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), texte)


def _resume(lignes: list[str]) -> str:
    return " · ".join(lignes[:MAX_DETAILS]) + (f" (et {len(lignes) - MAX_DETAILS} autre(s))"
                                                if len(lignes) > MAX_DETAILS else "")


def controler_appels_api(dossier_frontend: str) -> tuple[list[ControleQA], list[str], list[str]]:
    """Renvoie (controles, erreurs bloquantes pour le Frontend, avertissements)."""
    dossier = Path(dossier_frontend)
    hors_api, dans_api = [], 0
    adresses, constantes = {}, {}
    for fichier in fichiers_de_code(dossier, (".js",)):
        nom = fichier.relative_to(dossier).as_posix()
        texte = _sans_commentaires(fichier.read_text(encoding="utf-8", errors="replace"))
        appels = [texte.count("\n", 0, m.start()) + 1 for m in APPEL_API.finditer(texte)]
        if fichier.name == FICHIER_API or DOSSIER_API in fichier.relative_to(dossier).parts[:-1]:
            dans_api += len(appels)
        else:
            hors_api += [f"{nom} ligne {ligne} : appel à l'API à déplacer dans js/api/" for ligne in appels]
        for adresse in set(ADRESSE.findall(texte)):
            adresses.setdefault(adresse, []).append(nom)
        for constante in set(CONSTANTE_ADRESSE.findall(texte)):
            constantes.setdefault(constante, []).append(nom)

    repetees = [f"{a} écrite dans {len(f)} fichiers : {', '.join(f)}" for a, f in adresses.items() if len(f) > 1]
    repetees += [f"{c} défini dans {len(f)} fichiers : {', '.join(f)}" for c, f in constantes.items() if len(f) > 1]
    detail_ok = (f"{dans_api} appel(s), tous dans js/api/" if dans_api else "aucun appel à l'API dans le JavaScript")
    controles = [
        ControleQA(nom="Appels à l'API regroupés", resultat="echec" if hors_api else "ok",
                   detail=(_resume(hors_api) + (f" · {dans_api} appel(s) déjà dans js/api/" if dans_api else ""))
                   if hors_api else detail_ok, si_echec="Frontend"),
        ControleQA(nom="Adresse de l'API définie une fois", resultat="avertissement" if repetees else "ok",
                   detail=_resume(repetees) if repetees else "aucune adresse d'API écrite en double"),
    ]
    erreurs = [f"Appel a l'API hors de js/api/ : {e}. Regroupe les appels dans js/api/<domaine>.js et appelle "
               "ces fonctions depuis la page." for e in hors_api]
    return controles, erreurs, [f"Adresse de l'API en double : {r}" for r in repetees]
