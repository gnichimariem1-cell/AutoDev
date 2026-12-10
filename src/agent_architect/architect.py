import re
import subprocess
import os
import shutil
from src.common.schemas import SortiePO, SortieArchitecte
from src.common.regles import bloc_regles
from src.common.consommation import executer_claude

CLAUDE_BIN = shutil.which("claude") or "claude"


def _extraire_json(texte: str) -> str:
    """Claude Code encadre parfois sa reponse de balises markdown (```json ... ```)
    malgre la consigne de repondre "sans texte autour" : on les retire si presentes."""
    match = re.search(r"```(?:json)?\s*(.*?)\s*```", texte.strip(), re.DOTALL)
    return match.group(1).strip() if match else texte.strip()

PROMPT_SYSTEME = """Tu es un architecte logiciel. A partir des User Stories fournies, propose une
architecture applicative pour une API FastAPI + PostgreSQL (backend) consommee par un frontend
HTML/CSS/JS. Ne genere AUCUN code : uniquement une proposition d'architecture.

Reponds UNIQUEMENT avec un JSON valide, sans texte autour, au format exact :
{
  "stack_technique": ["FastAPI", "PostgreSQL", "SQLAlchemy", "..."],
  "structure_modules": ["app/main.py - point d'entree FastAPI", "app/core/db.py - connexion a la base",
                        "app/reservations/service.py - contrat : reserver, annuler",
                        "app/reservations/models.py - modeles SQLAlchemy du domaine", "..."],
  "justification": "explication concise des choix ci-dessus, 3-5 phrases"
}"""


def generer_architecture(user_stories: SortiePO, modification: str = "",
                         architecture_actuelle: SortieArchitecte | None = None) -> SortieArchitecte:
    """Architect Agent : propose la stack technique et la structure du projet
    a partir des User Stories, sans generer de code. Le resultat est ensuite
    transmis au Developer Agent (voir agent_orchestrateur/orchestrateur.py)
    qui le suit comme contrainte de generation.
    """
    prompt = f"{PROMPT_SYSTEME}{bloc_regles('architect')}\nUser Stories :\n{user_stories.model_dump_json(indent=2)}"
    if modification and architecture_actuelle:
        # « Demander une modification » : on met a jour l'architecture existante
        prompt = (f"{modification}Architecture actuelle (a garder, et a completer seulement si les changements "
                  f"l'exigent) :\n{architecture_actuelle.model_dump_json(indent=2)}\n"
                  "Reponds avec l'architecture COMPLETE mise a jour.\n\n" + prompt)

    resultat = executer_claude(
        [CLAUDE_BIN, "-p"],
        input=prompt,
        capture_output=True, text=True, timeout=int(os.environ.get("CLAUDE_TIMEOUT", 1200)),
        encoding="utf-8", errors="replace",
    )
    if resultat.returncode != 0:
        raise RuntimeError(f"Architect Agent a échoué : {resultat.stdout}\n{resultat.stderr}")

    return SortieArchitecte.model_validate_json(_extraire_json(resultat.stdout))
