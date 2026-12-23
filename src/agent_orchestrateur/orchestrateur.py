"""Agent Orchestrateur — role de Controleur dans l'organisation MVC du projet.

Ce module ne produit aucun livrable lui-meme : il coordonne les agents du
Modele (Product Owner, Architect, Developer, QA backend, Frontend, QA frontend,
Dockerization, Docker Validation) dans le bon ordre, gere les boucles de
correction (backend, frontend puis Docker), et renvoie le resultat final a la
Vue (src/agent_form/app.py).

La coordination est un graphe LangGraph, decoupe en :
- etat.py    : l'etat partage entre les noeuds (EtatPipeline)
- noeuds.py  : un noeud par agent + noeuds de correction + noeud d'echec
- routage.py : les decisions apres chaque QA (ok / corriger / abandon)
- graphe.py  : l'assemblage des noeuds et des aretes

Chaque etape est journalisee (src/common/logging_config.py) en console ET
dans logs/pipeline.log, pour retrouver precisement ou un run s'est arrete
meme en cas de crash ou de fermeture du terminal.

executer_pipeline_en_direct() renvoie l'etat apres chaque noeud (progression
en direct dans la Vue) ; executer_pipeline() renvoie seulement l'etat final.

Chaque nouveau run part d'un dossier de sortie vide : les fichiers du run
precedent sont deplaces dans archives/<id du run precedent>/ (archiver_sorties).
Une reprise, elle, garde le dossier tel quel.

L'etat est sauvegarde apres chaque noeud (sauvegarde.py). Un run qui a plante
peut etre repris avec reprendre_pipeline_en_direct(id_run) : il repart du noeud
qui a plante, sans refaire les etapes deja reussies.

Le dictionnaire retourne (l'etat final du graphe) contient la sortie de CHAQUE
agent atteint (pas seulement les rapports QA), pour que la Vue affiche le
detail agent par agent, meme en cas d'echec en cours de route.
"""
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from src.common.schemas import BesoinUtilisateur
from src.common.logging_config import configurer_logging
from src.agent_orchestrateur.graphe import construire_graphe, LIMITE_RECURSION
from src.agent_orchestrateur.sauvegarde import creer_checkpointer
from src.agent_orchestrateur import instantanes
from src.agent_orchestrateur.titres import titre_affiche

logger = configurer_logging()

GRAPHE = construire_graphe(checkpointer=creer_checkpointer())


class RepriseImpossible(Exception):
    """Le run demande n'existe pas ou n'a pas plante (termine normalement)."""


def nouvel_id_run(besoin: BesoinUtilisateur) -> str:
    """Ex : "todo-app-20261005-142530-3f9a" — lisible et unique."""
    slug = re.sub(r"[^a-z0-9]+", "-", besoin.titre_projet.lower()).strip("-")[:30] or "projet"
    return f"{slug}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:4]}"


DOSSIER_ARCHIVES = "archives"
# Fichier ecrit dans le dossier de sortie pour savoir a quel run il appartient
FICHIER_ID_RUN = ".id_run"


def archiver_sorties(dossier: str, id_run: str) -> Path | None:
    """Deplace le contenu de dossier (sorties du run precedent) dans
    archives/<id du run precedent>/, puis recree dossier vide, marque avec id_run.
    Sans cela, chaque run ecrit par-dessus les fichiers des precedents (ex : deux
    migrations Alembic "0001" en conflit, anciens tests relances par le QA).
    Retourne le dossier d'archive, ou None si dossier etait absent ou vide."""
    sortie = Path(dossier)
    archive = None
    if sortie.is_dir() and any(sortie.iterdir()):
        marqueur = sortie / FICHIER_ID_RUN
        nom = (marqueur.read_text().strip() if marqueur.exists() else
               f"{sortie.name}-{datetime.fromtimestamp(sortie.stat().st_mtime):%Y%m%d-%H%M%S}")
        archive = Path(DOSSIER_ARCHIVES) / nom
        if archive.exists():
            archive = archive.with_name(f"{nom}-{uuid.uuid4().hex[:4]}")
        archive.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sortie), str(archive))
        logger.info("Sorties du run precedent archivees dans %s", archive)
    sortie.mkdir(parents=True, exist_ok=True)
    (sortie / FICHIER_ID_RUN).write_text(id_run)
    return archive


def _config(id_run: str) -> dict:
    return {"configurable": {"thread_id": id_run}, "recursion_limit": LIMITE_RECURSION}


# --- Arreter un run apres l'etape en cours ---
# Ids des runs dont l'arret a ete demande depuis la Vue : _suivre le lit apres
# chaque etape. L'etape en cours se termine (rien n'est perdu), la suivante ne
# demarre pas ; le run reste INTERROMPU et se reprend la ou il s'est arrete.
# Valeur : le noeud apres lequel s'arreter, ou None pour « apres l'etape en cours ».
_ARRETS_DEMANDES: dict[str, str | None] = {}


def demander_arret(id_run: str, apres: str | None = None) -> None:
    """Arret du run a la fin de l'etape en cours (apres=None), ou a la fin de l'etape
    apres (un noeud du graphe, ex : "frontend") ; une nouvelle demande remplace l'ancienne."""
    if id_run:
        _ARRETS_DEMANDES[id_run] = apres
        logger.info("Arret demande pour le run '%s' (%s)", id_run,
                    f"apres l'etape '{apres}'" if apres else "a la fin de l'etape en cours")


def annuler_arret(id_run: str) -> None:
    _ARRETS_DEMANDES.pop(id_run, None)


def arret_demande(id_run: str) -> bool:
    return id_run in _ARRETS_DEMANDES


def arret_cible(id_run: str) -> str | None:
    """Le noeud apres lequel le run s'arretera (None : apres l'etape en cours)."""
    return _ARRETS_DEMANDES.get(id_run)


def _enregistrer_version(etat: dict, id_run: str, noeud: str) -> None:
    """Version du code apres l'etape, reliee a la sauvegarde LangGraph
    prise juste apres : un rejeu a partir de l'etape suivante remet ce code."""
    try:
        checkpoint = GRAPHE.get_state({"configurable": {"thread_id": id_run}}).config["configurable"].get("checkpoint_id")
        instantanes.enregistrer(etat.get("dossier_docker", "output"), id_run, noeud, checkpoint=checkpoint)
    except Exception as exc:  # une version manquee ne doit jamais arreter le run
        logger.warning("Version du code non enregistree apres '%s' : %s", noeud, exc)


def _suivre(entree, config: dict, etat: dict):
    """Execute le graphe et renvoie (noeud termine, etat courant) apres chaque noeud.
    stream_mode="updates" : chaque evenement contient les cles modifiees par le
    noeud ; l'etat n'ayant pas de reducer, les fusionner suffit a obtenir l'etat
    complet (identique a celui renvoye par GRAPHE.invoke).
    Apres chaque noeud : une version du code est enregistree, puis, si un arret a
    ete demande, le run s'arrete la (evenement "arret" ; etat["_arrete"] = derniere
    etape terminee, etat["_interrompu"] = etape qui n'a pas demarre)."""
    id_run = config["configurable"]["thread_id"]
    annuler_arret(id_run)  # une demande restee d'un run precedent ne compte pas
    # durability="sync" : la sauvegarde de chaque etape est ecrite avant que l'etape
    # suivante demarre, et avant que l'evenement arrive ici (la version du code y est reliee)
    for evenement in GRAPHE.stream(entree, config=config, stream_mode="updates", durability="sync"):
        for noeud, mise_a_jour in evenement.items():
            if noeud == "__interrupt__":  # arret avant l'approbation : signale juste apres
                continue
            etat.update(mise_a_jour or {})
            if noeud != "echec":
                _enregistrer_version(etat, id_run, noeud)
            yield noeud, etat
            a_arreter = arret_demande(id_run) and arret_cible(id_run) in (None, noeud)
            suivante = GRAPHE.get_state({"configurable": {"thread_id": id_run}}).next if a_arreter else ()
            if suivante:  # arret demande, et le run n'est pas fini
                annuler_arret(id_run)
                etat["_arrete"], etat["_interrompu"] = noeud, suivante[0]
                logger.info("=== Run '%s' arrete a la demande apres l'etape '%s' ===", id_run, noeud)
                yield "arret", etat
                return
    annuler_arret(id_run)
    if en_attente_d_approbation(config["configurable"]["thread_id"]):
        etat["_a_approuver"] = True
        yield "approbation", etat
        return
    if en_attente_de_decision(config["configurable"]["thread_id"]):
        etat["_a_decider"] = True
        yield "decision_securite", etat
        return

    if etat["succes"]:
        logger.info("%s", message_fin_de_run(etat))


def message_fin_de_run(etat) -> str:
    """Ligne du journal a la fin d'un run : le meme statut que celui affiche dans Runs existants
    (issue #12 : le journal annoncait SUCCES pour un run en ECHECS E2E ou en VALIDATION INCOMPLETE)."""
    titre = etat["besoin"].titre_projet
    if etapes_non_effectuees(etat):
        return f"=== Run termine avec VALIDATION INCOMPLETE pour '{titre}' (Docker non joignable ou navigateur absent) ==="
    echecs = getattr(etat.get("rapport_e2e"), "echecs", None)
    if echecs:
        return f"=== Run termine avec ECHECS E2E pour '{titre}' ({len(echecs)} scenario(s) encore en echec) ==="
    return f"=== Run termine avec SUCCES pour '{titre}' ==="


def executer_pipeline_en_direct(besoin: BesoinUtilisateur, dossier_backend="output/backend", dossier_frontend="output/frontend", dossier_docker="output"):
    """Execute le pipeline et renvoie (nom du noeud termine, etat courant) apres
    CHAQUE noeud, pour que la Vue affiche la progression en direct. Le dernier
    etat produit est l'etat final."""
    id_run = nouvel_id_run(besoin)
    logger.info("=== Nouveau run '%s' pour le projet '%s' ===", id_run, besoin.titre_projet)
    # dossier_docker contient dossier_backend et dossier_frontend (par defaut)
    archiver_sorties(dossier_docker, id_run)

    etat = {
        "id_run": id_run,
        "besoin": besoin,
        "dossier_backend": dossier_backend,
        "dossier_frontend": dossier_frontend,
        "dossier_docker": dossier_docker,
        "succes": True,
    }
    if besoin.modification_de:
        yield from _demarrer_modification(etat, besoin.modification_de)
        return
    yield from _suivre(dict(etat), _config(id_run), etat)


# Ce qu'un run « Demander une modification » reprend du run d'origine (en plus de son code)
# (rangees sous « <cle>_avant » : l'affichage ne doit pas croire ces etapes deja faites)
CLES_REPRISES_MODIFICATION = ("user_stories", "architecture", "plan_tests", "plan_e2e")


def _demarrer_modification(etat: dict, id_origine: str):
    """« Demander une modification » : le nouveau run repart du code de la derniere version du
    run d'origine (remis dans output/), de ses user stories, de son architecture, de son plan
    de test et de ses scenarios E2E. Le Product Owner commence : il ne met a jour que les user
    stories touchees, puis le run s'arrete pour faire approuver les changements."""
    origine = etat_du_run(id_origine)
    versions = instantanes.lire_versions(id_origine)
    if not origine.get("user_stories") or not versions:
        raise RepriseImpossible(f"Le run '{id_origine}' n'a pas de user stories ou de code a reprendre.")
    restaure = instantanes.restaurer(etat["dossier_docker"], id_origine, versions[-1]["n"])
    etat.update({f"{cle}_avant": origine[cle] for cle in CLES_REPRISES_MODIFICATION if origine.get(cle) is not None})
    instantanes.enregistrer(etat["dossier_docker"], etat["id_run"], "depart",
                            libelle=f"code du run d'origine (version {versions[-1]['n']})")
    logger.info("=== Modification '%s' du run '%s' : code repris (%d fichiers), demande : %s ===",
                etat["id_run"], id_origine, restaure["reecrits"], etat["besoin"].demande_modification[:200])
    yield from _suivre(dict(etat), _config(etat["id_run"]), etat)


def executer_pipeline(besoin: BesoinUtilisateur, dossier_backend="output/backend", dossier_frontend="output/frontend", dossier_docker="output"):
    """Execute le pipeline jusqu'au bout et renvoie l'etat final."""
    etat = None
    for _, etat in executer_pipeline_en_direct(besoin, dossier_backend, dossier_frontend, dossier_docker):
        pass
    return etat


def point_de_reprise(id_run: str):
    """Renvoie la sauvegarde a partir de laquelle reprendre le run id_run :
    - application arretee en plein noeud : la derniere sauvegarde (son noeud
      suivant n'a jamais termine) ;
    - agent qui a plante : la derniere sauvegarde AVANT le plantage (sans
      "erreur"), dont le noeud suivant est celui qui a plante.
    - validation Docker en echec a cause de la machine (ex : port occupe) : la
      derniere sauvegarde avant cette validation, pour la relancer une fois la
      machine liberee.
    Leve RepriseImpossible si le run est inconnu ou s'est termine sans plantage
    (succes, ou echec de QA apres MAX_TENTATIVES : le relancer ne changerait rien)."""
    config = {"configurable": {"thread_id": id_run}}
    derniere = GRAPHE.get_state(config)
    if not derniere.values:
        raise RepriseImpossible(f"Aucun run '{id_run}' dans les sauvegardes.")
    if derniere.next:
        return derniere
    rapport_docker = derniere.values.get("rapport_validation_docker")
    if rapport_docker and rapport_docker.erreur_environnement and not derniere.values.get("erreur"):
        for sauvegarde in GRAPHE.get_state_history(config):
            if sauvegarde.next == ("validation_docker",):
                return sauvegarde
    rapport_e2e = derniere.values.get("rapport_e2e")
    if (rapport_e2e and rapport_e2e.erreur_environnement and not derniere.values.get("erreur")
            and derniere.values.get("etape") == "e2e"):
        for sauvegarde in GRAPHE.get_state_history(config):
            if sauvegarde.next == ("e2e",):
                return sauvegarde
    if not derniere.values.get("erreur"):
        raise RepriseImpossible(f"Le run '{id_run}' s'est termine sans plantage : rien a reprendre.")
    for sauvegarde in GRAPHE.get_state_history(config):
        if sauvegarde.next and not sauvegarde.values.get("erreur"):
            return sauvegarde
    raise RepriseImpossible(f"Aucun point de reprise trouve pour le run '{id_run}'.")


def reprendre_pipeline_en_direct(id_run: str):
    """Reprend le run id_run a partir de point_de_reprise() ; meme format de
    sortie que executer_pipeline_en_direct()."""
    sauvegarde = point_de_reprise(id_run)
    logger.info("=== Reprise du run '%s' a l'etape %s ===", id_run, ", ".join(sauvegarde.next))
    marqueur = Path(sauvegarde.values["dossier_docker"]) / FICHIER_ID_RUN
    if marqueur.exists() and marqueur.read_text().strip() != id_run:
        logger.warning(
            "Le dossier %s contient les sorties du run '%s', pas de '%s' : celles de '%s' "
            "sont dans %s/%s/.", sauvegarde.values["dossier_docker"], marqueur.read_text().strip(),
            id_run, id_run, DOSSIER_ARCHIVES, id_run,
        )
    config = dict(sauvegarde.config, recursion_limit=LIMITE_RECURSION)
    yield from _suivre(None, config, dict(sauvegarde.values))


# Etapes que l'on peut rejouer, dans l'ordre du pipeline : libelle -> noeud du graphe
ETAPES_REJOUABLES = {
    "Product Owner": "po",
    "Architect": "architect",
    "Test Agent": "test_agent",
    "Developer": "developer",
    "QA backend": "qa_backend",
    "Frontend": "frontend",
    "QA frontend": "qa_frontend",
    "Dockerization": "dockerization",
    "Validation Docker": "validation_docker",
    "Sécurité": "securite",
    "Agent E2E": "generation_e2e",
    "Tests E2E": "e2e",
}


def etapes_atteintes(id_run: str) -> set[str]:
    """Noeuds que le run a atteints (on ne relance qu'a partir d'une etape vraiment faite)."""
    config = {"configurable": {"thread_id": id_run}}
    return {s.next[0] for s in GRAPHE.get_state_history(config) if s.next}


def point_de_rejeu(id_run: str, etape: str):
    """Renvoie la sauvegarde prise juste AVANT la premiere execution de l'etape
    (noeud du graphe) dans le run id_run : tout ce qui precede est reutilise,
    l'etape et la suite sont refaites. Leve RepriseImpossible si le run est
    inconnu, si l'etape n'a jamais ete atteinte, ou si les fichiers du run ont
    ete archives par un run plus recent (on ne melange pas deux projets)."""
    config = {"configurable": {"thread_id": id_run}}
    if not GRAPHE.get_state(config).values:
        raise RepriseImpossible(f"Aucun run '{id_run}' dans les sauvegardes.")
    # Apres un rejeu, l'historique contient aussi les anciennes branches du run.
    # On suit donc la lignee du dernier etat, en remontant ses parents : la
    # derniere sauvegarde trouvee en remontant est la premiere execution de
    # l'etape dans le rejeu le plus recent.
    historique = {s.config["configurable"]["checkpoint_id"]: s for s in GRAPHE.get_state_history(config)}
    courante = GRAPHE.get_state(config)
    trouvee = None
    while courante is not None:
        if courante.next == (etape,):
            trouvee = courante
        parent = courante.parent_config
        courante = historique.get(parent["configurable"]["checkpoint_id"]) if parent else None
    if trouvee is None:
        raise RepriseImpossible(f"Le run '{id_run}' n'a jamais atteint l'etape '{etape}' : rien a rejouer.")
    marqueur = Path(trouvee.values["dossier_docker"]) / FICHIER_ID_RUN
    if marqueur.exists() and marqueur.read_text().strip() != id_run:
        raise RepriseImpossible(
            f"Les fichiers de '{id_run}' ont ete archives dans {DOSSIER_ARCHIVES}/{id_run}/ par le run "
            f"'{marqueur.read_text().strip()}' : relancer le pipeline avec Lancer.")
    return trouvee


def rejouer_pipeline_en_direct(id_run: str, etape: str):
    """Rejoue le run id_run a partir de l'etape (noeud du graphe) ; meme format de
    sortie que executer_pipeline_en_direct(). Les sauvegardes d'origine restent :
    LangGraph cree une nouvelle branche a partir de la sauvegarde choisie."""
    sauvegarde = point_de_rejeu(id_run, etape)
    logger.info("=== Rejeu du run '%s' a partir de l'etape %s ===", id_run, etape)
    remettre_code_avant(id_run, sauvegarde)
    config = dict(sauvegarde.config, recursion_limit=LIMITE_RECURSION)
    yield from _suivre(None, config, dict(sauvegarde.values))


def remettre_code_avant(id_run: str, sauvegarde) -> str:
    """Avant un rejeu : remet output/ tel qu'il etait juste avant l'etape rejouee
    (version enregistree apres l'etape precedente). Le code actuel est d'abord
    garde comme version, pour pouvoir y revenir. Renvoie ce qui a ete fait."""
    dossier = sauvegarde.values.get("dossier_docker", "output")
    version = instantanes.version_du_checkpoint(id_run, sauvegarde.config["configurable"].get("checkpoint_id"))
    if version is None:
        logger.info("Aucune version du code enregistree avant cette etape : output/ n'est pas remis en arriere.")
        return "aucune version"
    modifies = instantanes.modifies_a_la_main(dossier, id_run)
    if modifies:
        logger.warning("%s fichier(s) modifie(s) depuis la derniere version vont etre remplaces (gardes dans la "
                       "version « avant le rejeu ») : %s", len(modifies), ", ".join(modifies))
    instantanes.enregistrer(dossier, id_run, "avant_rejeu", libelle="avant le rejeu")
    resultat = instantanes.restaurer(dossier, id_run, version["n"])
    logger.info("Code remis a la version n° %s (apres '%s') : %s fichier(s) reecrit(s), %s efface(s)",
                version["n"], version["etape"], resultat["reecrits"], resultat["effaces"])
    return f"version n° {version['n']}"


def versions_du_code(id_run: str) -> list[dict]:
    """Les versions du code du run, de la plus recente a la plus ancienne."""
    return list(reversed(instantanes.lire_versions(id_run)))


def restaurer_version(id_run: str, numero: int) -> dict:
    """Remet output/ a la version numero du run (sans relancer d'agent). Le code
    actuel est d'abord garde comme nouvelle version. Refuse si les fichiers du run
    ont ete archives par un run plus recent (on ecraserait un autre projet)."""
    valeurs = etat_du_run(id_run)
    if not valeurs:
        raise RepriseImpossible(f"Aucun run '{id_run}' dans les sauvegardes.")
    dossier = valeurs.get("dossier_docker", "output")
    marqueur = Path(dossier) / FICHIER_ID_RUN
    if marqueur.exists() and marqueur.read_text().strip() != id_run:
        raise RepriseImpossible(
            f"Les fichiers de '{id_run}' ont ete archives par le run '{marqueur.read_text().strip()}' : "
            "output/ contient un autre projet.")
    gardee = instantanes.enregistrer(dossier, id_run, "avant_restauration", libelle="avant la restauration")
    resultat = instantanes.restaurer(dossier, id_run, int(numero))
    logger.info("Run '%s' : code remis a la version n° %s", id_run, numero)
    return dict(resultat, gardee=gardee["n"] if gardee else None)


# --- Historique des runs (onglet « Runs existants » de la Vue) ---

def _date_du_run(id_run: str) -> str:
    """Date lisible tiree de l'ID (ex : ...-20261010-133753-... -> 10/10/2026 13:37)."""
    m = re.search(r"(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})\d{2}", id_run)
    return f"{m[3]}/{m[2]}/{m[1]} {m[4]}:{m[5]}" if m else ""


def etat_du_run(id_run: str) -> dict:
    """Dernier etat sauvegarde du run (vide s'il est inconnu)."""
    snapshot = GRAPHE.get_state({"configurable": {"thread_id": id_run}})
    etat = dict(snapshot.values or {})
    if snapshot.next == ("approbation",):
        etat["_a_approuver"] = True
    elif snapshot.next == ("decision_securite",):
        etat["_a_decider"] = True
    elif snapshot.next and etat:
        etat["_interrompu"] = snapshot.next[0]  # arrete avant cette etape (a la demande ou application fermee)
    return etat


def en_attente_d_approbation(id_run: str) -> bool:
    """Le run s'est arrete apres le Product Owner : ses user stories attendent d'etre relues."""
    return GRAPHE.get_state({"configurable": {"thread_id": id_run}}).next == ("approbation",)


def en_attente_de_decision(id_run: str) -> bool:
    """Le run s'est arrete apres la Securite : des remarques de Claude attendent tes choix."""
    return GRAPHE.get_state({"configurable": {"thread_id": id_run}}).next == ("decision_securite",)


def preparer_decision_securite(id_run: str, choix: dict) -> None:
    """Avant de reprendre un run en pause « a decider » : tes choix, remarque par remarque."""
    if not en_attente_de_decision(id_run):
        raise RepriseImpossible(f"Le run '{id_run}' n'attend pas de décision de sécurité.")
    GRAPHE.update_state({"configurable": {"thread_id": id_run}}, {"choix_securite": dict(choix)})


def preparer_approbation(id_run: str, precisions: str = "", user_stories=None, renvoyer_po=None) -> None:
    """Avant de reprendre un run en attente : sans precisions, il continue a l'Architect ;
    avec des precisions, elles sont ajoutees a la demande et, si renvoyer_po (par defaut :
    des qu'il y a des precisions), le Product Owner refait les user stories (puis le run
    s'arrete de nouveau pour la relecture). user_stories : les user stories apres les
    decisions de l'utilisateur (refusees, modifiees, ajoutees), gardees telles quelles."""
    if not en_attente_d_approbation(id_run):
        raise RepriseImpossible(f"Le run '{id_run}' n'attend pas d'approbation.")
    config = {"configurable": {"thread_id": id_run}}
    precisions = (precisions or "").strip()
    renvoyer = bool(precisions) if renvoyer_po is None else bool(renvoyer_po)
    mise_a_jour = {"renvoyer_po": renvoyer}
    valeurs = GRAPHE.get_state(config).values
    if precisions:
        besoin = valeurs["besoin"]
        mise_a_jour["besoin"] = besoin.model_copy(update={
            "description": besoin.description.rstrip()
            + "\n\nPrecisions apres relecture des user stories : " + precisions})
    if user_stories is not None and not renvoyer:
        mise_a_jour["user_stories"] = user_stories
        if valeurs.get("user_stories_avant") is not None:
            from src.agent_orchestrateur import modification as modif
            mise_a_jour["changements_us"] = modif.comparer_user_stories(valeurs["user_stories_avant"], user_stories)
    GRAPHE.update_state(config, mise_a_jour)


def etapes_non_effectuees(valeurs) -> list[str]:
    """Etapes sautees parce que Docker n'etait pas joignable : le run s'est termine,
    mais l'application n'a ete ni demarree ni testee de bout en bout."""
    sautees = []
    validation = valeurs.get("rapport_validation_docker")
    if validation is not None and not getattr(validation, "docker_disponible", True):
        sautees.append("docker")
    e2e = valeurs.get("rapport_e2e")
    if (e2e is not None and not getattr(e2e, "docker_disponible", True)
            and "desactiv" not in " ".join(getattr(e2e, "erreurs", []) or []).lower()):
        sautees.append("e2e")
    if e2e is not None and getattr(e2e, "docker_disponible", True) and getattr(e2e, "navigateur", True) is False:
        sautees.append("interface")  # Chromium absent : seuls les scenarios API ont ete lances
    return sautees


def historique_runs(limite: int = 30) -> list[dict]:
    """Les runs sauvegardes, du plus recent au plus ancien. Pour chacun :
    id_run, titre, date, statut (SUCCES, VALIDATION INCOMPLETE, ECHECS E2E, BLOCAGE MACHINE, ECHEC, PLANTAGE, INTERROMPU),
    etape (ou il s'est arrete), archive (fichiers deplaces par un run plus recent)."""
    saver = GRAPHE.checkpointer
    if hasattr(saver, "setup"):
        saver.setup()  # cree les tables si aucun run n'a encore ete sauvegarde
    with getattr(saver, "lock", None) or _verrou_factice():
        lignes = saver.conn.execute(
            "SELECT thread_id, MAX(checkpoint_id) AS dernier FROM checkpoints "
            "GROUP BY thread_id ORDER BY dernier DESC LIMIT ?", (limite,)).fetchall()
    runs = []
    for id_run, _ in lignes:
        snapshot = GRAPHE.get_state({"configurable": {"thread_id": id_run}})
        valeurs = snapshot.values or {}
        if not valeurs:
            continue
        if valeurs.get("demande_a_preciser"):
            statut, etape = "A PRECISER", "po"
        elif valeurs.get("erreur"):
            statut, etape = "PLANTAGE", valeurs.get("etape", "")
        elif snapshot.next == ("approbation",):
            statut, etape = "A APPROUVER", "po"
        elif snapshot.next == ("decision_securite",):
            statut, etape = "A DECIDER", "securite"
        elif snapshot.next:
            statut, etape = "INTERROMPU", snapshot.next[0]
        elif valeurs.get("succes"):
            sautees = etapes_non_effectuees(valeurs)
            if sautees:
                statut = "VALIDATION INCOMPLETE"
                etape = ("docker (non effectuee)" if "docker" in sautees
                         else "e2e (non effectues)" if "e2e" in sautees else "e2e (interface non testee)")
            elif getattr(valeurs.get("rapport_e2e"), "echecs", None):
                # Des scenarios echouent encore apres toutes les corrections : pas un succes
                statut, etape = "ECHECS E2E", "e2e"
            else:
                statut, etape = "SUCCES", ""
        else:
            statut, etape = "ECHEC", valeurs.get("etape", "")
            validation = valeurs.get("rapport_validation_docker")
            if etape == "docker" and validation is not None and getattr(validation, "erreur_environnement", False):
                etape = "docker (machine)"
            e2e = valeurs.get("rapport_e2e")
            if etape == "e2e" and e2e is not None and getattr(e2e, "erreur_environnement", False):
                etape = "e2e (machine)"
            if str(etape).endswith("(machine)"):
                statut = "BLOCAGE MACHINE"  # probleme de la machine, pas du code genere
        marqueur = Path(valeurs.get("dossier_docker", "output")) / FICHIER_ID_RUN
        archive = marqueur.exists() and marqueur.read_text().strip() != id_run
        besoin = valeurs.get("besoin")
        runs.append({"id_run": id_run, "titre": titre_affiche(besoin) if besoin else id_run,
                     "modification_de": getattr(besoin, "modification_de", "") if besoin else "",
                     "architecture": bool(valeurs.get("architecture")),
                     "date": _date_du_run(id_run), "statut": statut, "etape": etape, "archive": archive})
    return runs


class _verrou_factice:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False
