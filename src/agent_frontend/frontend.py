import json
import subprocess
import shutil
from pathlib import Path
from src.common.schemas import BesoinUtilisateur, SortiePO, SortieFrontend, SortieArchitecte
from src.agent_test.testeur import bloc_besoin
from src.common.regles import bloc_regles
from src.common.consommation import executer_claude

CLAUDE_BIN = shutil.which("claude") or "claude"

PROMPT_TEMPLATE = """Génère un frontend web statique (HTML/CSS/JavaScript vanilla, sans framework
ni étape de build) dans {dossier_sortie}, qui consomme l'API backend déjà générée dans {dossier_backend}.

Commence par lire les routes de {dossier_backend}/app/routers/ pour connaître les endpoints exacts
(chemins, méthodes HTTP, corps de requête/réponse) et respecte-les précisément.

User Stories à couvrir :
{user_stories_json}

{bloc_besoin}{bloc_conception}
Contraintes :
- index.html est le point d'entrée (page d'accueil) ; crée autant de pages que nécessaire, avec
  du JavaScript et du CSS partagés entre les pages.
- Si l'API permet de creer une ressource dont une autre depend (ex : creer un membre avant
  d'emprunter), prevois l'ecran correspondant : l'utilisateur ne doit jamais avoir a passer
  par la base de donnees.
- Utilise fetch() pour appeler l'API (URL de base configurable à un seul endroit, ex: http://localhost:8000).
- Écris les fichiers directement sur disque.
"""


def _bloc_conception(architecture: SortieArchitecte | None, organisation_interface: str) -> str:
    """Organisation de l'interface demandee dans le formulaire + pages prevues par
    l'Architect Agent (ses modules "frontend/...", les autres concernent le backend)."""
    bloc = ""
    if organisation_interface.strip():
        bloc += f"\nOrganisation de l'interface demandée par l'utilisateur :\n{organisation_interface.strip()}\n"
    if architecture:
        pages = [m.removeprefix("frontend/") for m in architecture.structure_modules
                 if m.split(" - ")[0].strip().startswith("frontend/")]
        if pages:
            bloc += ("\nPages et fichiers prévus par l'Architect Agent (chemins relatifs au dossier "
                     "du frontend) :\n" + "\n".join(f"- {p}" for p in pages) + "\n")
    return bloc


def _lister_fichiers(dossier_sortie: str) -> list[str]:
    return [str(p) for p in Path(dossier_sortie).rglob("*") if p.is_file()]


def generer_frontend(
    user_stories: SortiePO,
    dossier_backend: str = "output/backend",
    dossier_sortie: str = "output/frontend",
    architecture: SortieArchitecte | None = None,
    organisation_interface: str = "",
    besoin: BesoinUtilisateur | None = None,
    modification: str = "",
) -> SortieFrontend:
    Path(dossier_sortie).mkdir(parents=True, exist_ok=True)
    prompt = modification + PROMPT_TEMPLATE.format(
        dossier_sortie=dossier_sortie,
        dossier_backend=dossier_backend,
        user_stories_json=user_stories.model_dump_json(indent=2),
        bloc_besoin=bloc_besoin(besoin, "Chaque comportement decrit dans ce besoin doit etre accessible depuis l'interface."),
        bloc_conception=_bloc_conception(architecture, organisation_interface),
    ) + bloc_regles("frontend")

    resultat = executer_claude(
        [CLAUDE_BIN, "-p", "--allowedTools", "Read,Write,Edit,Bash"],
        input=prompt,
        capture_output=True, text=True, timeout=600,
        encoding="utf-8", errors="replace",
    )
    if resultat.returncode != 0:
        raise RuntimeError(
            f"Claude Code a échoué (frontend) : {resultat.stdout}\n{resultat.stderr}"
        )

    return SortieFrontend(
        fichiers_generes=_lister_fichiers(dossier_sortie),
        resume_technique=resultat.stdout[:500],
    )


def appliquer_corrections_frontend(
    rapport_erreurs: list[str], dossier_sortie: str = "output/frontend"
) -> SortieFrontend:
    prompt = f"""Corrige le frontend dans {dossier_sortie}. Voici les erreurs QA à résoudre :
{json.dumps(rapport_erreurs, ensure_ascii=False, indent=2)}
{bloc_regles('frontend')}"""

    resultat = executer_claude(
        [CLAUDE_BIN, "-p", "--allowedTools", "Read,Write,Edit,Bash"],
        input=prompt,
        capture_output=True, text=True, timeout=1200,
        encoding="utf-8", errors="replace",
    )
    if resultat.returncode != 0:
        raise RuntimeError(
            f"Correction échouée (frontend) : {resultat.stdout}\n{resultat.stderr}"
        )

    return SortieFrontend(
        fichiers_generes=_lister_fichiers(dossier_sortie),
        resume_technique=resultat.stdout[:500],
    )
