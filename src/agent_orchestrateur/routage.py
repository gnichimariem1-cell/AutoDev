"""Decisions du graphe (aretes conditionnelles) : apres chaque QA, continuer
("ok"), demander une correction ("corriger") ou abandonner ("abandon").
Apres les autres noeuds : continuer, ou abandonner si l'agent a plante.

Fonctions pures (aucun appel d'agent, aucun effet de bord) : testables seules.
"""
from src.agent_orchestrateur.etat import EtatPipeline, MAX_TENTATIVES


def continuer_ou_abandonner(etat: EtatPipeline) -> str:
    return "abandon" if etat.get("erreur") else "continuer"


def apres_po(etat: EtatPipeline) -> str:
    """Apres le Product Owner : l'approbation si la relecture est demandee, sinon l'Architect."""
    if etat.get("erreur"):
        return "abandon"
    return "approbation" if getattr(etat.get("besoin"), "relire_user_stories", False) else "continuer"


def apres_approbation(etat: EtatPipeline) -> str:
    """Apres l'approbation : le Product Owner refait les user stories s'il y a des precisions."""
    return "po" if etat.get("renvoyer_po") else "architect"


def router_qa_backend(etat: EtatPipeline) -> str:
    if etat.get("erreur"):
        return "abandon"
    if etat["rapport_backend"].succes:
        return "ok"
    if etat["tentative_backend"] >= MAX_TENTATIVES:
        # Avant d'abandonner, le Test Agent verifie une fois si ce sont ses tests qui sont faux
        return "abandon" if etat.get("tests_revises") or not etat.get("plan_tests") else "reviser_tests"
    return "corriger"


def router_qa_frontend(etat: EtatPipeline) -> str:
    if etat.get("erreur"):
        return "abandon"
    if etat["rapport_frontend"].succes:
        return "ok"
    if etat["tentative_frontend"] >= MAX_TENTATIVES:
        return "abandon"
    return "corriger"


def router_validation_docker(etat: EtatPipeline) -> str:
    if etat.get("erreur"):
        return "abandon"
    rapport = etat["rapport_validation_docker"]
    # Docker non joignable : validation ignoree, le pipeline reste en succes
    if not rapport.docker_disponible or rapport.succes:
        return "ok"
    # Erreur de la machine (ex : port occupe) : inutile de demander une correction
    if rapport.erreur_environnement or etat["tentative_docker"] >= MAX_TENTATIVES:
        return "abandon"
    return "corriger"


def router_securite(etat: EtatPipeline) -> str:
    """Apres l'Agent Securite : "ok" vers l'Agent E2E, "corriger" (l'agent qui a ecrit
    le fichier), ou "abandon" apres MAX_TENTATIVES."""
    if etat.get("erreur"):
        return "abandon"
    if etat["rapport_securite"].succes:
        from src.agent_securite.securite import pause_active, a_decider
        if pause_active() and not etat.get("securite_decidee") and a_decider(etat["rapport_securite"]):
            return "decider"  # pause : l'utilisateur choisit avant l'Agent E2E
        return "ok"
    if etat["tentative_securite"] >= MAX_TENTATIVES:
        return "abandon"
    return "corriger"


def apres_decision_securite(etat: EtatPipeline) -> str:
    """Apres tes choix : les remarques envoyees partent a leur agent, sinon l'Agent E2E."""
    if etat.get("erreur"):
        return "abandon"
    return "corriger" if etat["rapport_securite"].corrections else "ok"


def router_e2e(etat: EtatPipeline) -> str:
    """Apres les tests E2E : "fin" (le run se termine en succes, les scenarios encore en
    echec restent dans le rapport), "corriger", ou "abandon" si un agent a plante."""
    if etat.get("erreur"):
        return "abandon"
    rapport = etat["rapport_e2e"]
    if not rapport.docker_disponible or rapport.succes:
        return "fin"
    # Erreur de la machine (ex : port occupe) : arret, le run sera repris avec Relancer
    if rapport.erreur_environnement:
        return "abandon"
    if not rapport.echecs:
        return "fin"
    if etat.get("tentative_e2e", 1) >= MAX_TENTATIVES:
        return "fin"
    return "corriger"
