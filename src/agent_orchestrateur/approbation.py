"""Approbation des user stories : ce que l'utilisateur decide sur chacune.

Au moment de l'approbation, toutes les user stories sont confirmees par defaut.
L'utilisateur peut en refuser (elles sont retirees), en modifier (description et
criteres), ou en ajouter. Une user story ajoutee sans criteres est completee par le
Product Owner ; le run s'arrete ensuite de nouveau pour une derniere relecture.

Les decisions sont un dict simple, garde dans l'interface :
  {"refusees": ["US3"], "modifiees": {"US5": {"description": "...", "criteres": ["..."]}},
   "ajoutees": [{"titre": "...", "description": "...", "criteres": ["..."], "po": False}]}
"""
import re

from src.common.schemas import SortiePO, UserStory


def decisions_vides() -> dict:
    return {"refusees": [], "modifiees": {}, "ajoutees": []}


def normaliser(decisions) -> dict:
    """Decisions completes, meme si elles viennent d'un etat vide ou ancien."""
    d = decisions_vides()
    if isinstance(decisions, dict):
        d["refusees"] = list(decisions.get("refusees") or [])
        d["modifiees"] = dict(decisions.get("modifiees") or {})
        d["ajoutees"] = list(decisions.get("ajoutees") or [])
    return d


def criteres_depuis_texte(texte: str) -> list[str]:
    """Un critere par ligne (les puces en debut de ligne sont retirees)."""
    lignes = [re.sub(r"^\s*[-*•]\s*", "", ligne).strip() for ligne in (texte or "").splitlines()]
    return [ligne for ligne in lignes if ligne]


def _numero(identifiant: str) -> int:
    trouve = re.search(r"(\d+)$", identifiant or "")
    return int(trouve.group(1)) if trouve else 0


def ids_des_ajouts(sortie: SortiePO, decisions: dict) -> list[str]:
    """Identifiants donnes aux user stories ajoutees : a la suite des existantes."""
    depart = max([_numero(us.id) for us in sortie.user_stories] or [0])
    return [f"US{depart + i}" for i in range(1, len(normaliser(decisions)["ajoutees"]) + 1)]


def a_des_changements(decisions) -> bool:
    d = normaliser(decisions)
    return bool(d["refusees"] or d["modifiees"] or d["ajoutees"])


def renvoyer_au_po(decisions, precisions_questions: str = "") -> bool:
    """Le Product Owner doit-il refaire les user stories ? Oui si une reponse change un de
    ses choix, ou si une user story ajoutee attend qu'il ecrive ses criteres."""
    return bool(precisions_questions.strip()) or any(a.get("po") for a in normaliser(decisions)["ajoutees"])


def appliquer(sortie: SortiePO, decisions) -> SortiePO:
    """Les user stories apres les decisions : refusees retirees, modifiees remplacees,
    ajoutees a la fin. Les questions du Product Owner sont gardees."""
    d = normaliser(decisions)
    stories = []
    for us in sortie.user_stories:
        if us.id in d["refusees"]:
            continue
        modif = d["modifiees"].get(us.id)
        if modif:
            us = us.model_copy(update={
                "description": modif.get("description") or us.description,
                "criteres_acceptation": modif.get("criteres") or us.criteres_acceptation})
        stories.append(us)
    for identifiant, ajout in zip(ids_des_ajouts(sortie, d), d["ajoutees"]):
        stories.append(UserStory(id=identifiant, titre=ajout["titre"],
                                 description=ajout.get("description") or ajout["titre"],
                                 criteres_acceptation=list(ajout.get("criteres") or []),
                                 priorite=ajout.get("priorite") or "moyenne"))
    return sortie.model_copy(update={"user_stories": stories})


def precisions(sortie: SortiePO, decisions) -> str:
    """Les decisions en une consigne : elle est ajoutee a la demande (pour que le Product
    Owner les applique s'il refait les user stories, et pour qu'une relance les garde)."""
    d = normaliser(decisions)
    titres = {us.id: us.titre for us in sortie.user_stories}
    lignes = [f"- retirer la user story {i} ({titres.get(i, '?')})" for i in d["refusees"]]
    for i, modif in d["modifiees"].items():
        criteres = "; ".join(modif.get("criteres") or [])
        lignes.append(f"- {i} ({titres.get(i, '?')}) devient : {modif.get('description', '')}"
                      + (f" ; criteres : {criteres}" if criteres else ""))
    for identifiant, ajout in zip(ids_des_ajouts(sortie, d), d["ajoutees"]):
        criteres = "; ".join(ajout.get("criteres") or [])
        suite = (f" ; criteres : {criteres}" if criteres else "")
        if ajout.get("po"):
            suite += " ; ecris ses criteres d'acceptation"
        lignes.append(f"- ajouter la user story {identifiant} « {ajout['titre']} » : "
                      f"{ajout.get('description') or ajout['titre']}{suite}")
    if not lignes:
        return ""
    return ("decisions de l'utilisateur sur les user stories, a appliquer telles quelles :\n"
            + "\n".join(lignes))


def resume(sortie: SortiePO, decisions) -> str:
    """Une ligne pour l'interface : combien de user stories confirmees, refusees..."""
    d = normaliser(decisions)
    total = len(sortie.user_stories)
    refusees = len([i for i in d["refusees"] if i in {us.id for us in sortie.user_stories}])
    modifiees = len([i for i in d["modifiees"] if i not in d["refusees"]])
    confirmees = total - refusees - modifiees
    morceaux = [f"{confirmees} confirmée(s)"]
    if modifiees:
        morceaux.append(f"{modifiees} modifiée(s)")
    if refusees:
        morceaux.append(f"{refusees} refusée(s)")
    if d["ajoutees"]:
        morceaux.append(f"{len(d['ajoutees'])} ajoutée(s)")
    return " · ".join(morceaux)
