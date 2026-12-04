"""Experience : le Test Agent est-il utile avant le Developer ?

Trois runs repartent des MEMES user stories et de la MEME architecture qu'un run
deja fait (le run de depart) ; seul l'ordre des tests change (besoin.ordre_tests) :
- "avant" : le pipeline normal, Test Agent puis Developer ;
- "apres" : Developer, puis le Test Agent ecrit les tests d'apres les user stories ;
- "sans"  : aucun Test Agent, le QA backend verifie seulement que l'API se charge.
Ils passent l'un apres l'autre dans la file d'attente.

Ce module calcule les mesures a comparer (fonctions pures, testables seules) et
garde les defauts trouves a la main dans un petit fichier JSON.
Une experience donne une indication, pas une preuve : l'IA ne repond jamais deux
fois pareil ; il faut la refaire 2 ou 3 fois et voir si l'ecart se repete.
"""
import json
import os
from datetime import datetime
from pathlib import Path

from src.common.schemas import BesoinUtilisateur

MODES = {
    "avant": "A · tests avant le code",
    "apres": "B · tests après le code",
    "sans": "C · sans Test Agent",
}
EXPLICATIONS = {
    "avant": "Le pipeline actuel : Test Agent, puis Developer.",
    "apres": "Developer d'abord, puis le Test Agent écrit les tests à partir des user stories.",
    "sans": "Aucun test de l'API : le QA backend vérifie seulement que l'API se charge.",
}
# Etapes qui appellent l'IA (chacune = un appel a Claude) : sert d'estimation du cout
ETAPES_IA = {"po", "architect", "test_agent", "developer", "correction_backend", "revision_tests", "frontend",
             "correction_frontend", "dockerization", "correction_docker", "generation_e2e", "correction_e2e"}


def _fichier_defauts() -> Path | None:
    chemin = os.environ.get("EXPERIENCES_JSON", "checkpoints/experiences.json")
    return Path(chemin) if chemin else None


def besoins_de_l_experience(besoin_depart: BesoinUtilisateur, id_depart: str,
                            modes: list[str] | None = None) -> list[BesoinUtilisateur]:
    """Les demandes de l'experience (par defaut A, B et C), dans l'ordre A, B, C."""
    return [besoin_depart.model_copy(update={"ordre_tests": mode, "experience_de": id_depart,
                                             "relire_user_stories": False})
            for mode in MODES if modes is None or mode in modes]


def titre_affiche(besoin: BesoinUtilisateur) -> str:
    """« Labo IA · B · tests après le code » pour un run de l'experience, sinon le titre."""
    if getattr(besoin, "experience_de", ""):
        return f"{besoin.titre_projet} · {MODES.get(besoin.ordre_tests, besoin.ordre_tests)}"
    if getattr(besoin, "modification_de", ""):
        return f"{besoin.titre_projet} · modification {besoin.numero_modification or 1}"
    return besoin.titre_projet


def _heure(texte: str) -> datetime | None:
    try:
        return datetime.strptime(texte, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


# Un ecart de plus de PAUSE_MAX entre deux etapes est une pause (limite du compte Claude,
# file en pause, machine eteinte) et n'est pas compte dans la duree : aucune etape ne dure
# aussi longtemps.
PAUSE_MAX = 90 * 60


def duree_sans_pauses(versions: list[dict]) -> float | None:
    """Secondes de travail, de la premiere a la derniere etape, sans les pauses."""
    heures = [h for h in (_heure(v.get("heure")) for v in versions) if h]
    if len(heures) < 2:
        return None
    ecarts = ((b - a).total_seconds() for a, b in zip(heures, heures[1:]))
    return sum(e for e in ecarts if 0 <= e <= PAUSE_MAX)


def _duree(secondes: float | None) -> str:
    if secondes is None:
        return "—"
    minutes = round(secondes / 60)
    return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min"


def mesures(valeurs: dict, versions: list[dict], statut: str = "") -> dict:
    """Mesures d'un run de l'experience, lues dans son etat final et ses versions du code
    (une version est enregistree apres chaque etape, avec son heure)."""
    etapes = [v.get("etape") for v in versions]
    backend = valeurs.get("rapport_backend")
    e2e = valeurs.get("rapport_e2e")
    essais = list(getattr(e2e, "essais", None) or [])
    premier = f"{essais[0].reussis}/{essais[0].total}" if essais else (
        f"{e2e.reussis}/{e2e.total}" if e2e is not None and e2e.total else "—")
    sans_tests = getattr(valeurs.get("besoin"), "ordre_tests", "avant") == "sans"
    return {
        "statut": statut or "—",
        "duree": _duree(duree_sans_pauses(versions)),
        "appels_ia": sum(1 for e in etapes if e in ETAPES_IA),
        "corrections_backend": "—" if sans_tests and not etapes.count("correction_backend")
        else etapes.count("correction_backend"),
        "corrections_frontend": etapes.count("correction_frontend"),
        "corrections_docker": etapes.count("correction_docker"),
        "corrections_e2e": etapes.count("correction_e2e"),
        "e2e_premier_essai": premier,
        "e2e_fin": f"{e2e.reussis}/{e2e.total}" if e2e is not None and e2e.total else "—",
        "tests_api": "—" if backend is None or sans_tests
        else f"{backend.tests_passes + backend.tests_echoues} · {backend.couverture_pct:.0f} %",
    }


LIGNES = [
    ("statut", "Statut", ""),
    ("duree", "Durée", "sans les pauses (limite Claude, file en pause)"),
    ("appels_ia", "Appels à l'IA", "estimation du coût"),
    ("corrections_backend", "Corrections du backend", "demandées par les tests de l'API"),
    ("corrections_frontend", "Corrections du frontend", ""),
    ("corrections_docker", "Corrections Docker", ""),
    ("corrections_e2e", "Corrections E2E", "demandées par les tests E2E"),
    ("e2e_premier_essai", "Tests E2E au premier essai", "avant toute correction"),
    ("e2e_fin", "Tests E2E à la fin", ""),
    ("tests_api", "Tests de l'API · couverture", ""),
    ("defauts", "Défauts trouvés à la main", "grille du scénario de démo"),
]


def lire_defauts() -> dict:
    """{id du run: nombre de defauts trouves a la main}."""
    fichier = _fichier_defauts()
    if fichier is None or not fichier.exists():
        return {}
    try:
        return json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def enregistrer_defauts(par_run: dict) -> None:
    """Garde les defauts trouves a la main ({id du run: nombre}, None = efface)."""
    fichier = _fichier_defauts()
    if fichier is None:
        return
    defauts = lire_defauts()
    for id_run, nombre in par_run.items():
        if not id_run:
            continue
        if nombre is None or nombre == "":
            defauts.pop(id_run, None)
        else:
            defauts[id_run] = int(nombre)
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(json.dumps(defauts, ensure_ascii=False, indent=1), encoding="utf-8")
