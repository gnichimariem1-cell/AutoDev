"""Decisions de l'utilisateur sur les remarques de la revue OWASP par Claude.

- « Ignorer » : la remarque reste dans le rapport, avec la raison donnee.
- « Envoyer au Developer » : le Developer corrige le code (Claude), les tests du Test Agent
  sont remis puis relances, et une nouvelle version du code est gardee (Versions du code,
  donc aussi git) : on peut revenir en arriere.

Les decisions sont rangees a part (checkpoints/securite/<run>.json), pas dans l'etat du
graphe : un run fini reste fini, rien n'est relance. Apres des envois, relancer les Tests
E2E verifie que rien n'est casse.
"""
import json
from datetime import datetime
from pathlib import Path

from src.agent_dev.developer import appliquer_corrections
from src.agent_qa.qa import lancer_tests
from src.agent_test.testeur import restaurer_tests
from src.agent_orchestrateur import instantanes

DOSSIER_DECISIONS = Path("checkpoints") / "securite"


def _fichier(id_run: str) -> Path:
    return DOSSIER_DECISIONS / f"{id_run}.json"


def lire_decisions(id_run: str) -> dict[str, dict]:
    """{id de la remarque: {"decision", "note", "date"}}."""
    try:
        return json.loads(_fichier(id_run).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _enregistrer(id_run: str, id_remarque: str, decision: str, note: str) -> None:
    decisions = lire_decisions(id_run)
    decisions[id_remarque] = {"decision": decision, "note": note,
                              "date": datetime.now().strftime("%Y-%m-%d %H:%M")}
    _fichier(id_run).parent.mkdir(parents=True, exist_ok=True)
    _fichier(id_run).write_text(json.dumps(decisions, ensure_ascii=False, indent=1), encoding="utf-8")


def avec_decisions(id_run: str, remarques: list) -> list:
    """Les remarques du rapport, avec la decision prise pour chacune (s'il y en a une)."""
    decisions = lire_decisions(id_run) if id_run else {}
    return [r.model_copy(update={"decision": decisions[r.id]["decision"], "note_decision": decisions[r.id]["note"]})
            if r.id in decisions else r for r in remarques]


def consigne(remarque) -> str:
    return (f"Remarque de securite {remarque.id} ({remarque.categorie}, user story {remarque.user_story or '-'}) : "
            f"{remarque.fichier} ligne {remarque.ligne} : {remarque.probleme} {remarque.explication} "
            f"Correction proposee : {remarque.proposition} "
            "Corrige seulement ce probleme, sans casser les tests existants ni changer le reste du comportement.")


def decider(etat: dict, id_remarque: str, decision: str, note: str = "") -> str:
    """Applique la decision et renvoie le message a afficher. etat : le dernier etat du run."""
    id_run = etat.get("id_run", "")
    rapport = etat.get("rapport_securite")
    remarque = next((r for r in getattr(rapport, "remarques", None) or [] if r.id == id_remarque), None)
    if remarque is None:
        return f"Remarque {id_remarque} introuvable dans ce run."
    if id_remarque in lire_decisions(id_run):
        return f"La remarque {id_remarque} est déjà décidée."
    if decision == "ignoree":
        _enregistrer(id_run, id_remarque, "ignoree", note.strip() or "sans raison donnée")
        return f"Remarque {id_remarque} ignorée : elle reste dans le rapport avec ta raison."
    if decision != "envoyee":
        return f"Décision inconnue : {decision}"
    dossier_backend = etat.get("dossier_backend", "output/backend")
    appliquer_corrections([consigne(remarque)], dossier_backend)
    if etat.get("tests_originaux"):
        restaurer_tests(dossier_backend, etat["tests_originaux"])  # les tests restent ceux du Test Agent
    qa = lancer_tests(dossier_backend)
    total = qa.tests_passes + qa.tests_echoues
    version = instantanes.enregistrer(etat.get("dossier_docker", "output"), id_run, "correction_securite",
                                      libelle=f"après la remarque {id_remarque} (Developer)")
    note_tests = f"tests {qa.tests_passes}/{total}" + (" ✓" if qa.succes else " ✗ : relancer à partir de « QA backend »")
    if version:
        note_tests += f" · version n° {version['n']}"
    _enregistrer(id_run, id_remarque, "envoyee", note_tests)
    return (f"Remarque {id_remarque} corrigée par le Developer : {note_tests}. "
            "Relance les Tests E2E pour vérifier que l'application marche toujours.")


# --- Pause « a decider » : tes choix, gardes jusqu'a « Valider mes choix et continuer » ---

def _fichier_choix(id_run: str) -> Path:
    return DOSSIER_DECISIONS / f"{id_run}.choix.json"


def lire_choix(id_run: str) -> dict[str, dict]:
    """{id de la remarque: {"decision": "envoyee"|"ignoree", "note"}} (pas encore valides)."""
    try:
        return json.loads(_fichier_choix(id_run).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def choisir(id_run: str, id_remarque: str, decision: str, note: str = "") -> None:
    """Un clic sur « Envoyer » ou « Ignorer » pendant la pause ; un second clic sur le meme
    choix l'annule. Rien n'est corrige avant la validation."""
    choix = lire_choix(id_run)
    if choix.get(id_remarque, {}).get("decision") == decision:
        choix.pop(id_remarque)
    else:
        choix[id_remarque] = {"decision": decision, "note": note.strip()}
    _fichier_choix(id_run).parent.mkdir(parents=True, exist_ok=True)
    _fichier_choix(id_run).write_text(json.dumps(choix, ensure_ascii=False, indent=1), encoding="utf-8")


def effacer_choix(id_run: str) -> None:
    _fichier_choix(id_run).unlink(missing_ok=True)
