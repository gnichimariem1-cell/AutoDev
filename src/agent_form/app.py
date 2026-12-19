import functools
import html
import os
import re
import tempfile
import threading
import time

from dotenv import load_dotenv

# Charge .env avant tout import qui lit l'environnement : les sous-processus `claude`
# heritent ainsi de ANTHROPIC_API_KEY / CLAUDE_CONFIG_DIR (compte Claude du projet).
# Les variables deja definies (ex. par docker compose) restent prioritaires.
load_dotenv()

from pathlib import Path

import gradio as gr
from src.common.logging_config import configurer_logging
from src.common.schemas import BesoinUtilisateur, AnalyseDemande, ScenarioDemande
from src.agent_po.analyse_demande import (
    analyse_active, analyser_demande, analyse_par_les_regles, QUESTIONS_PAR_DEFAUT,
)
from src.agent_orchestrateur.etat import MAX_TENTATIVES
from src.common.consommation import consommation_du_run, FENETRES
from src.agent_orchestrateur.orchestrateur import (
    executer_pipeline_en_direct, reprendre_pipeline_en_direct, point_de_reprise, RepriseImpossible,
    rejouer_pipeline_en_direct, point_de_rejeu, ETAPES_REJOUABLES, etapes_atteintes,
    historique_runs, etat_du_run, FICHIER_ID_RUN, etapes_non_effectuees, DOSSIER_ARCHIVES,
    preparer_approbation, en_attente_d_approbation, en_attente_de_decision, preparer_decision_securite, demander_arret, annuler_arret, arret_demande, arret_cible, versions_du_code,
    restaurer_version,
)
from src.agent_orchestrateur.instantanes import (resume as resume_version, version_du_checkpoint, lire_versions,
                                                 modifies_a_la_main)
from src.agent_orchestrateur.titres import titre_affiche
from src.agent_orchestrateur import modification as modif
from src.agent_orchestrateur import approbation as appro
from src.agent_orchestrateur import historique_git
from src.agent_securite import decisions as decisions_securite
from src.agent_securite.securite import a_decider
from src.agent_orchestrateur.file_attente import (
    FileAttente, ProjetDejaDansLaFile, meme_projet, chemin_par_defaut, conseil, EN_ATTENTE, EN_COURS, TERMINE, ECHEC, ARRETE_MACHINE, REMIS,
    A_APPROUVER, ARRETE_MAIN,
)

logger = configurer_logging()

LONGUEUR_MAX_DESCRIPTION = 1000
LONGUEUR_MAX_CHAMP_COURT = 200
MOTIFS_SUSPECTS = [
    r"ignor[ez]?\s+(les\s+)?(instructions|consignes)",
    r"ignore\s+(previous|all)\s+instructions",
    r"system\s*prompt",
    r"\bact\s+as\b",
]


# Champs du formulaire qui ne peuvent pas etre vides (defaut D4)
CHAMPS_OBLIGATOIRES = ("Titre du projet", "Description", "Utilisateurs cibles", "Fonctionnalites cles")


def valider_besoin(titre, description, utilisateurs, fonctionnalites, structure):
    """Validation basique cote AutoDev, en complement des garde-fous propres
    a Claude Code. Renvoie un message d'erreur (str) si invalide, ou None si OK.
    """
    champs_courts = {"Titre du projet": titre, "Utilisateurs cibles": utilisateurs}
    for nom, valeur in champs_courts.items():
        if valeur and len(valeur) > LONGUEUR_MAX_CHAMP_COURT:
            return f"{nom} trop long (max {LONGUEUR_MAX_CHAMP_COURT} caracteres)."

    if description and len(description) > LONGUEUR_MAX_DESCRIPTION:
        return f"Description trop longue (max {LONGUEUR_MAX_DESCRIPTION} caracteres)."

    texte_complet = " ".join(filter(None, [titre, description, utilisateurs, fonctionnalites, structure]))
    for motif in MOTIFS_SUSPECTS:
        if re.search(motif, texte_complet, re.IGNORECASE):
            return (
                "Le texte saisi contient un motif qui ressemble a une tentative "
                "d'instruction destinee a l'IA plutot qu'a une description de projet. "
                "Reformule ta demande."
            )

    # Defaut D4 : les champs obligatoires ne doivent pas etre vides.
    valeurs = {"Titre du projet": titre, "Description": description,
               "Utilisateurs cibles": utilisateurs, "Fonctionnalites cles": fonctionnalites}
    vides = [nom for nom in CHAMPS_OBLIGATOIRES if not (valeurs[nom] or "").strip(" ,\n\t")]
    if vides:
        return "Champ obligatoire vide : " + ", ".join(vides) + "."
    return None


def collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure):
    besoin = BesoinUtilisateur(
        titre_projet=titre,
        description=description,
        utilisateurs_cibles=utilisateurs,
        fonctionnalites_cles=[f.strip() for f in fonctionnalites.split(",") if f.strip()],
        structure_projet=structure,
    )
    return besoin


def _section_product_owner(resultat) -> str:
    analyse = resultat.get("demande_a_preciser")
    if analyse:
        lignes = [f"   - Scenario {chr(65 + i)} : {sc.titre_projet} — {sc.difference}"
                  for i, sc in enumerate(analyse.scenarios)] or [f"   - {q}" for q in analyse.questions]
        return ("1. Product Owner Agent — DEMANDE A PRECISER (aucun code genere)\n"
                + ("   Manques : " + ", ".join(analyse.manques) + "\n" if analyse.manques else "")
                + "\n".join(lignes) + "\n")
    user_stories = resultat.get("user_stories")
    if not user_stories:
        return "1. Product Owner Agent\n   (non atteint)\n"
    titres = [f"   - {us.titre} [{us.priorite}]" for us in user_stories.user_stories]
    besoin = resultat.get("besoin")
    origine = f"   Origine : {besoin.origine}\n" if besoin is not None and getattr(besoin, "origine", "") else ""
    return (
        "1. Product Owner Agent — OK\n" + origine +
        f"   {len(user_stories.user_stories)} User Stories generees :\n"
        + "\n".join(titres) + "\n"
    )


def _section_architect(resultat) -> str:
    architecture = resultat.get("architecture")
    if not architecture:
        return "2. Architect Agent\n   (non atteint)\n"
    modules = [f"   - {m}" for m in architecture.structure_modules]
    return (
        "2. Architect Agent — OK\n"
        f"   Stack technique : {', '.join(architecture.stack_technique)}\n"
        "   Structure des modules :\n" + "\n".join(modules) + "\n"
        f"   Justification : {architecture.justification}\n"
    )


def _section_test_agent(resultat) -> str:
    plan = resultat.get("plan_tests")
    if not plan:
        return "2b. Test Agent\n   (non atteint)\n"
    cas = [f"   - {c.id} {c.methode} {c.route} -> {c.code_attendu} : {c.scenario}" for c in plan.cas]
    revision = "   Tests revises une fois apres l'echec des corrections\n" if resultat.get("tests_revises") else ""
    return (
        "2b. Test Agent — OK (tests ecrits avant le code)\n"
        f"   {len(plan.cas)} cas de test, {len(plan.fichiers_tests)} fichiers de tests\n"
        + "\n".join(cas) + "\n" + revision
    )


def _section_developer(resultat) -> str:
    sortie_dev = resultat.get("sortie_dev")
    if not sortie_dev:
        return "3. Developer Agent\n   (non atteint)\n"
    return (
        "3. Developer Agent — OK\n"
        f"   Fichiers generes : {len(sortie_dev.fichiers_generes)}\n"
        f"   Resume : {sortie_dev.resume_technique[:300]}\n"
    )


def _section_qa_backend(resultat) -> str:
    rapport_be = resultat.get("rapport_backend")
    if not rapport_be:
        return "4. QA Agent (backend)\n   (non atteint)\n"
    statut = "OK" if rapport_be.succes else "ECHEC"
    texte = (
        f"4. QA Agent (backend) — {statut} (tentative {resultat.get('tentative_backend', '?')})\n"
        f"   Tests passes : {rapport_be.tests_passes}\n"
        f"   Tests echoues : {rapport_be.tests_echoues}\n"
        f"   Couverture de code : {rapport_be.couverture_pct:.1f}%\n"
    )
    if not rapport_be.succes:
        texte += "   Erreurs :\n" + "\n".join(f"     - {e}" for e in rapport_be.erreurs) + "\n"
    return texte


def _section_frontend(resultat) -> str:
    sortie_fe = resultat.get("sortie_frontend")
    if not sortie_fe:
        return "5. Frontend Agent\n   (non atteint)\n"
    return (
        "5. Frontend Agent — OK\n"
        f"   Fichiers generes : {len(sortie_fe.fichiers_generes)}\n"
        f"   Resume : {sortie_fe.resume_technique[:300]}\n"
    )


RESULTATS_CONTROLE = {"ok": ("✓ OK", "#15603A", ""), "echec": ("✗ ÉCHEC", "#991B1B", "#FEF2F2"),
                      "avertissement": ("⚠ avertissement", "#92400E", "#FFFBEB"),
                      "non verifie": ("○ non vérifié", "#6B7280", "#F9FAFB")}


def _resume_controles(controles) -> str:
    """« 4 contrôles réussis · 1 erreur · 1 avertissement » pour la ligne d'une carte QA."""
    n = lambda r: sum(1 for c in controles if c.resultat == r)  # noqa: E731
    morceaux = [f"{n('ok')} contrôle(s) réussi(s)"]
    for cle, mot in (("echec", "en échec"), ("avertissement", "avertissement(s)"), ("non verifie", "non vérifié(s)")):
        if n(cle):
            morceaux.append(f"{n(cle)} {mot}")
    return " · ".join(morceaux)


def _tableau_controles(controles, style_table, style_th, style_td) -> str:
    """Le tableau « Contrôles » d'un QA : contrôle, résultat, détail, ce qui se passe en cas d'échec."""
    lignes = ""
    for c in controles:
        texte, couleur, fond = RESULTATS_CONTROLE.get(c.resultat, (c.resultat, "#374151", ""))
        si_echec = f"bloque → {c.si_echec}" if c.si_echec else "signalé"
        lignes += (f'<tr style="background:{fond}"><td {style_td}>{_e(c.nom)}</td>'
                   f'<td {style_td}><b style="color:{couleur}">{texte}</b></td>'
                   f"<td {style_td}>{_e(c.detail)}</td><td {style_td}>{si_echec}</td></tr>")
    return (f"<table {style_table}><tr><th {style_th}>Contrôle</th><th {style_th}>Résultat</th>"
            f"<th {style_th}>Détail</th><th {style_th}>Si échec</th></tr>{lignes}</table>")


def bilan_revue(resultat) -> dict:
    """Remarques de Claude du run, avec tes decisions : corrigees (seules ou envoyees par toi),
    ignorees, a decider. Les avertissements sans IA (bandit moyen, Docker...) a part."""
    rapport = resultat.get("rapport_securite")
    remarques = decisions_securite.avec_decisions(resultat.get("id_run", ""), getattr(rapport, "remarques", None) or [])
    auto = list(getattr(rapport, "corrigees_auto", None) or [])
    return {"corrigees": len(auto) + sum(1 for r in remarques if r.decision == "envoyee" or (r.auto and not r.decision)),
            "ignorees": sum(1 for r in remarques if r.decision == "ignoree"),
            "a_decider": sum(1 for r in remarques if not r.decision and not r.auto),
            "total": len(auto) + len(remarques),
            "sans_ia": [a for a in getattr(rapport, "avertissements", None) or [] if not a.startswith("Revue IA")]}


def texte_revue(bilan) -> str:
    """« revue de Claude : 4 remarques (1 corrigée, 3 ignorées) » ; vide sans remarque."""
    if not bilan["total"]:
        return ""
    morceaux = [f"{bilan[cle]} {mot}" for cle, mot in (("corrigees", "corrigée(s)"), ("ignorees", "ignorée(s)"),
                                                       ("a_decider", "à décider")) if bilan[cle]]
    return f"revue de Claude : {bilan['total']} remarque(s) ({', '.join(morceaux)})"


DECISIONS_REMARQUE = {"envoyee": ("envoyée au Developer", "#047857"), "ignoree": ("ignorée", "#6B7280")}


STYLE_BOUTON_REMARQUE = ("min-height:30px;padding:0 12px;border-radius:8px;font-size:13px;font-weight:600;"
                         "cursor:pointer;margin-right:8px;border:1px solid ")


def _boutons_choix(r, id_run, choix) -> str:
    """Pendant la pause « a decider » : les deux choix, le choix fait en couleur (un second clic l'annule)."""
    fait = (choix or {}).get(r.id, {})
    envoi = fait.get("decision") == "envoyee"
    ignore = fait.get("decision") == "ignoree"
    raison = (f'<div style="margin-top:6px;font-size:13px;color:#4A4A45">Raison : {_e(fait.get("note") or "—")}</div>'
              if ignore else "")
    return (
        '<div style="margin-top:8px">'
        f'<button type="button" data-remarque-action="choisir-envoyer|{_e(id_run)}|{_e(r.id)}" style="{STYLE_BOUTON_REMARQUE}'
        f'{"#F97316;background:#F97316;color:#FFFFFF" if envoi else "#D1D5DB;background:#FFFFFF;color:#374151"}">'
        f'{"✓ " if envoi else ""}Envoyer au Developer</button>'
        f'<button type="button" data-remarque-action="choisir-ignorer|{_e(id_run)}|{_e(r.id)}" style="{STYLE_BOUTON_REMARQUE}'
        f'{"#6B7280;background:#E5E7EB;color:#111827" if ignore else "#D1D5DB;background:#FFFFFF;color:#374151"}">'
        f'{"✓ " if ignore else ""}Ignorer</button></div>{raison}')


def _cartes_remarques(remarques, id_run="", choix=None) -> str:
    """Une carte par remarque de la revue OWASP de Claude : categorie, confiance, user story,
    fichier et ligne, proposition, et la decision si elle est prise (sinon, avec id_run :
    les boutons « Envoyer au Developer » et « Ignorer »)."""
    cartes = ""
    for r in remarques:
        decision = ""
        if r.auto and not r.decision:
            decision = ('<div style="margin-top:6px;font-size:13px;font-weight:600;color:#047857">'
                        "Envoyée automatiquement à l'agent du fichier : confiance forte et contraire à "
                        f"{_e(r.user_story)}</div>")
        elif not r.decision and id_run and choix is not None:
            decision = _boutons_choix(r, id_run, choix)
        elif not r.decision and id_run:
            decision = (
                '<div style="margin-top:8px">'
                f'<button type="button" data-remarque-action="envoyer|{_e(id_run)}|{_e(r.id)}" '
                f'style="{STYLE_BOUTON_REMARQUE}#F97316;background:#F97316;color:#FFFFFF">Envoyer au Developer</button>'
                f'<button type="button" data-remarque-action="ignorer|{_e(id_run)}|{_e(r.id)}" '
                f'style="{STYLE_BOUTON_REMARQUE}#D1D5DB;background:#FFFFFF;color:#374151">Ignorer (faux problème)</button>'
                "</div>")
        if r.decision:
            texte, couleur = DECISIONS_REMARQUE.get(r.decision, (r.decision, "#374151"))
            decision = (f'<div style="margin-top:6px;font-size:13px;font-weight:600;color:{couleur}">'
                        f"Décision : {_e(texte)}{' — ' + _e(r.note_decision) if r.note_decision else ''}</div>")
        us = f' · {_e(r.user_story)}' if r.user_story else ""
        cartes += (
            '<div style="border:1px solid #F5D9A8;background:#FFFBEB;border-radius:10px;padding:10px 12px;'
            'margin-bottom:8px;font-size:13.5px">'
            f'<div style="margin-bottom:4px"><b>{_e(r.id)}</b> · <span style="font-weight:700;color:#92400E">'
            f'{_e(r.categorie)}</span> · confiance {_e(r.confiance)}{us}</div>'
            f'<div><b>{_e(r.probleme)}</b> {_e(r.explication)}</div>'
            f'<div style="margin-top:4px;color:#4A4A45"><code>{_e(r.fichier)}</code> ligne {r.ligne}'
            f'{" · Proposition : " + _e(r.proposition) if r.proposition else ""}</div>{decision}</div>')
    return cartes


def _section_qa_frontend(resultat) -> str:
    rapport_fe = resultat.get("rapport_frontend")
    if not rapport_fe:
        return "6. QA Agent (frontend)\n   (non atteint)\n"
    statut = "OK" if rapport_fe.succes else "ECHEC"
    texte = (
        f"6. QA Agent (frontend) — {statut} (tentative {resultat.get('tentative_frontend', '?')})\n"
        f"   Fichiers verifies : {len(rapport_fe.fichiers_verifies)}\n"
    )
    if not rapport_fe.succes:
        texte += "   Erreurs :\n" + "\n".join(f"     - {e}" for e in rapport_fe.erreurs) + "\n"
    avertissements = getattr(rapport_fe, "avertissements", None) or []
    if avertissements:
        texte += "   Avertissements (ne bloquent pas) :\n" + "\n".join(f"     - {a}" for a in avertissements) + "\n"
    return texte


def _section_dockerization(resultat) -> str:
    rapport_dock = resultat.get("rapport_dockerisation")
    if not rapport_dock:
        return "7. Dockerization Agent\n   (non atteint)\n"
    return (
        "7. Dockerization Agent — OK\n"
        f"   Fichiers generes : {len(rapport_dock.fichiers_generes)} (dans output/)\n"
        f"   Resume : {rapport_dock.resume_technique[:300]}\n"
    )


def _section_validation_docker(resultat) -> str:
    rapport = resultat.get("rapport_validation_docker")
    if not rapport:
        return "8. Docker Validation Agent\n   (non atteint)\n"
    if not rapport.docker_disponible:
        return "8. Docker Validation Agent — NON EFFECTUEE\n   Docker n'est pas joignable depuis le pipeline.\n"
    statut = "OK" if rapport.succes else "ECHEC"
    lignes = [f"   - {e.nom} : {'OK' if e.succes else 'ÉCHEC'}" for e in rapport.etapes]
    texte = (
        f"8. Docker Validation Agent — {statut} (tentative {resultat.get('tentative_docker', '?')})\n"
        + "\n".join(lignes) + "\n"
    )
    if not rapport.succes:
        if rapport.erreur_environnement:
            texte += "   Probleme sur la machine (pas dans la configuration generee) :\n"
        texte += "   Erreurs :\n" + "\n".join(f"     - {e}" for e in rapport.erreurs) + "\n"
    return texte


def _section_securite(resultat) -> str:
    rapport = resultat.get("rapport_securite")
    if not rapport:
        return "Securite\n   (non atteinte)\n"
    texte = (f"Securite — {'OK' if rapport.succes else 'ECHEC'} (tentative {resultat.get('tentative_securite', '?')})\n"
             + "\n".join(f"   - {c.nom} : {c.resultat} — {c.detail}" for c in rapport.controles) + "\n")
    if rapport.erreurs:
        texte += "   A corriger :\n" + "\n".join(f"     - {e}" for e in rapport.erreurs) + "\n"
    for r in decisions_securite.avec_decisions(resultat.get("id_run", ""), getattr(rapport, "remarques", None) or []):
        texte += (f"   Remarque de Claude {r.id} [{r.categorie}, confiance {r.confiance}] {r.fichier} ligne {r.ligne} : "
                  f"{r.probleme}{' — ' + r.decision if r.decision else ''}\n")
    return texte


def _section_agent_e2e(resultat) -> str:
    plan = resultat.get("plan_e2e")
    if not plan:
        return "9. Agent E2E\n   (non atteint)\n"
    if not plan.active:
        return "9. Agent E2E — NON EFFECTUE (desactive ou Docker non joignable)\n"
    lignes = [f"   - {s.id} [{s.type}] {s.user_story} : {s.description}" for s in plan.scenarios]
    return f"9. Agent E2E — OK ({len(plan.scenarios)} scenarios)\n" + "\n".join(lignes) + "\n"


def _section_tests_e2e(resultat) -> str:
    rapport = resultat.get("rapport_e2e")
    if not rapport:
        return "10. Tests E2E\n   (non atteint)\n"
    if not rapport.docker_disponible:
        return "10. Tests E2E — NON EFFECTUES\n   " + " ".join(rapport.erreurs) + "\n"
    tentative = resultat.get("tentative_e2e", 1)
    statut = "OK" if rapport.succes else "SCENARIOS EN ECHEC (le run n'est pas bloque)"
    texte = (f"10. Tests E2E — {statut} : {rapport.reussis}/{rapport.total} scenarios reussis "
             f"(essai {tentative}/{MAX_TENTATIVES})\n")
    if rapport.remarque:
        texte += f"   {rapport.remarque}\n"
    for ignore in getattr(rapport, "ignores", None) or []:
        texte += f"   NON VERIFIE {ignore.id} (ignore) : {ignore.message}\n"
    if not rapport.succes:
        texte += "   Erreurs :\n" + "\n".join(f"     - {e[:500]}" for e in rapport.erreurs) + "\n"
    return texte


SECTIONS = {
    "Product Owner": _section_product_owner,
    "Architect": _section_architect,
    "Test Agent": _section_test_agent,
    "Developer": _section_developer,
    "QA Backend": _section_qa_backend,
    "Frontend": _section_frontend,
    "QA Frontend": _section_qa_frontend,
    "Dockerization": _section_dockerization,
    "Validation Docker": _section_validation_docker,
    "Sécurité": _section_securite,
    "Agent E2E": _section_agent_e2e,
    "Tests E2E": _section_tests_e2e,
}
TOUTES_LES_SECTIONS = list(SECTIONS.keys())

# Libelles des noeuds du graphe (src/agent_orchestrateur/graphe.py), pour
# afficher la progression en direct et les plantages.
LIBELLES_NOEUDS = {
    "po": "Product Owner Agent",
    "architect": "Architect Agent",
    "test_agent": "Test Agent",
    "developer": "Developer Agent",
    "qa_backend": "QA Agent (backend)",
    "correction_backend": "Correction du backend",
    "revision_tests": "Revision des tests (Test Agent)",
    "frontend": "Frontend Agent",
    "qa_frontend": "QA Agent (frontend)",
    "correction_frontend": "Correction du frontend",
    "dockerization": "Dockerization Agent",
    "validation_docker": "Docker Validation Agent",
    "correction_docker": "Correction de la config Docker",
    "securite": "Agent Securite",
    "correction_securite": "Correction de securite",
    "decision_securite": "Tes choix sur les remarques de securite",
    "generation_e2e": "Agent E2E",
    "e2e": "Tests E2E",
    "correction_e2e": "Correction apres les tests E2E",
    "echec": "Arret du pipeline",
    "approbation": "Relecture des user stories",
    "arret": "Arret demande",
}


def _libelle_etape(noeud) -> str:
    """Nom court d'une etape (noeud du graphe), comme dans « Relancer a partir de »."""
    return next((libelle for libelle, n in ETAPES_REJOUABLES.items() if n == noeud),
                LIBELLES_NOEUDS.get(noeud, noeud or "?"))


def _ligne_titre(resultat) -> str:
    if resultat.get("_a_approuver"):
        return ("⏸ A APPROUVER — réponds aux questions du Product Owner dans « Run en cours », "
                "puis approuve les user stories")
    if resultat.get("_a_decider"):
        return ("⏸ A DECIDER — choisis pour chaque remarque de sécurité (carte Sécurité), "
                "puis « Valider mes choix et continuer »")
    noeud_en_cours = resultat.get("_en_cours")
    if not noeud_en_cours and not resultat.get("erreur") and (resultat.get("_arrete") or resultat.get("_interrompu")):
        quand = (f"arrete a ta demande apres « {_libelle_etape(resultat['_arrete'])} »" if resultat.get("_arrete")
                 else f"arrete avant « {_libelle_etape(resultat.get('_interrompu'))} »")
        return f"⏸ INTERROMPU — {quand} : relance-le « La ou il s'est arrete » (onglet « Runs existants »)"
    if noeud_en_cours and resultat.get("erreur"):
        return f"⏳ ARRET EN COURS — plantage de : {LIBELLES_NOEUDS.get(noeud_en_cours, noeud_en_cours)}"
    if noeud_en_cours:
        return f"⏳ EN COURS — derniere etape terminee : {LIBELLES_NOEUDS.get(noeud_en_cours, noeud_en_cours)}"
    if resultat["succes"] and etapes_non_effectuees(resultat):
        if etapes_non_effectuees(resultat) == ["interface"]:
            return "⚠️ VALIDATION INCOMPLETE — scenarios d'interface non joues : navigateur absent de l'image AutoDev"
        return "⚠️ VALIDATION INCOMPLETE — Validation Docker et tests E2E non effectues : Docker n'etait pas joignable"
    if resultat["succes"]:
        return "✅ SUCCES — pipeline complet"
    if resultat.get("demande_a_preciser"):
        return ("❓ DEMANDE A PRECISER — le Product Owner a arrete le run avant tout developpement.\n"
                "Cree un nouveau projet avec une demande plus precise (onglet « Nouveau projet »).")
    etape = resultat.get("etape", "?")
    if resultat.get("erreur"):
        return (
            f"❌ PLANTAGE a l'etape \"{LIBELLES_NOEUDS.get(etape, etape)}\"\n"
            f"Erreur : {resultat['erreur']}"
        )
    return f"❌ ECHEC a l'etape \"{etape}\""


def construire_rapport_detaille(resultat, sections_choisies=None) -> str:
    """Construit un rapport texte agent par agent. sections_choisies filtre
    quelles sections apparaissent. None = tout afficher (valeur par defaut,
    utilisee au tout premier appel) ; une liste (meme vide) = respecter
    exactement ce qui est coche, y compris si l'utilisateur a tout decoche.
    Les etapes non atteintes (pipeline arrete avant) sont marquees comme
    telles plutot que simplement omises ; pendant un run (cle "_en_cours"),
    elles sont marquees "(en attente)".
    """
    if sections_choisies is None:
        sections_choisies = TOUTES_LES_SECTIONS

    en_cours = bool(resultat.get("_en_cours"))
    corps = [_ligne_titre(resultat), "=" * 50]
    for nom in TOUTES_LES_SECTIONS:
        if nom in sections_choisies:
            section = SECTIONS[nom](resultat)
            corps.append(section.replace("(non atteint)", "(en attente)") if en_cours else section)

    if not sections_choisies:
        corps.append("(Aucune section cochee — coche au moins une case ci-dessus pour voir le detail.)")

    if resultat["succes"] and not en_cours and "Dockerization" in sections_choisies:
        corps.append("Code source genere dans : output/backend/ et output/frontend/\nConfig Docker generee dans : output/\n")
    return "\n".join(corps)


def _user_stories_json(resultat) -> str:
    user_stories = resultat.get("user_stories")
    return user_stories.model_dump_json(indent=2) if user_stories else "{}"


def _boutons(actifs: bool):
    """Mise a jour des boutons "Lancer" et "Reprendre" : desactives pendant un
    run, pour eviter deux pipelines en parallele sur le meme dossier output/."""
    return gr.update(interactive=actifs), gr.update(interactive=actifs)


# Pendant une etape longue (ex : Developer Agent, ~10 min), la page est
# rafraichie a cet intervalle (en secondes) avec le temps ecoule.
INTERVALLE_RAFRAICHISSEMENT = 5


class RunEnArrierePlan:
    """Execute un run du pipeline dans un thread, independamment de la page.

    Avant, le pipeline avancait seulement quand Gradio demandait la suite a la
    page : si la page perdait sa connexion pendant une etape longue, le run
    restait fige apres cette etape. Ici le thread va jusqu'au bout quoi qu'il
    arrive cote navigateur ; la page ne fait que suivre les evenements, et peut
    s'y rattacher apres un rechargement (suivre_run_actif)."""

    def __init__(self, evenements, id_run="", titre=""):
        self.id_run = id_run
        self.titre = titre
        self.evenements = []  # (noeud termine, etat) dans l'ordre
        self.termine = False
        self.exception = None
        self.debut = time.time()
        self.debut_etape = self.debut
        self._condition = threading.Condition()
        threading.Thread(target=self._executer, args=(evenements,), daemon=True).start()

    def _executer(self, evenements):
        try:
            for noeud, etat in evenements:
                with self._condition:
                    self.id_run = etat.get("id_run", self.id_run)
                    self.evenements.append((noeud, dict(etat)))
                    self.debut_etape = time.time()
                    self._condition.notify_all()
        except Exception as e:
            self.exception = e
        finally:
            with self._condition:
                self.termine = True
                self._condition.notify_all()

    def attendre(self, deja_vus: int, timeout: float):
        """Attend (au plus timeout s) un evenement au-dela des deja_vus premiers,
        ou la fin du run. Renvoie (nouveaux evenements, run termine)."""
        with self._condition:
            self._condition.wait_for(lambda: len(self.evenements) > deja_vus or self.termine, timeout)
            return self.evenements[deja_vus:], self.termine


# Dernier run lance depuis cette application (en cours ou termine)
_run_actif: RunEnArrierePlan | None = None
_verrou_run = threading.Lock()


def _demarrer_run(evenements, id_run="", titre="") -> RunEnArrierePlan | None:
    """Demarre un run en arriere-plan, sauf si un autre est encore en cours
    (deux runs en parallele ecriraient dans le meme dossier output/)."""
    global _run_actif
    with _verrou_run:
        if _run_actif and not _run_actif.termine:
            return None
        _run_actif = RunEnArrierePlan(evenements, id_run, titre)
        return _run_actif


def _nouveau_run_de_la_file(besoin):
    return _demarrer_run(executer_pipeline_en_direct(besoin), titre=titre_affiche(besoin))


def _reprise_de_la_file(id_run):
    point_de_reprise(id_run)  # leve RepriseImpossible tout de suite (ex : run archive)
    return _demarrer_run(reprendre_pipeline_en_direct(id_run), id_run)


# File d'attente : les projets ajoutes sont lances l'un apres l'autre (voir file_attente.py)
FILE = FileAttente(_nouveau_run_de_la_file, _reprise_de_la_file, chemin=chemin_par_defaut())


def _message_run_deja_en_cours():
    id_run = _run_actif.id_run or "(en cours de demarrage)"
    return (f"⚠️ Un run est deja en cours (ID : {id_run}). Attends sa fin ou recharge la page "
            "pour suivre sa progression (detail aussi dans logs/pipeline.log).",
            gr.update(), gr.update(), *_boutons(False), id_run)


def _duree(secondes: float) -> str:
    minutes, secondes = divmod(int(secondes), 60)
    return f"{minutes} min {secondes:02d} s" if minutes else f"{secondes} s"


def _suivre_dans_la_vue(run: RunEnArrierePlan, sections_choisies, sortie_initiale):
    """Generateur : Gradio met a jour l'affichage a chaque `yield`, donc apres
    chaque etape du pipeline, et toutes les INTERVALLE_RAFRAICHISSEMENT s
    pendant une etape longue. Sorties : rapport, User Stories JSON, etat,
    bouton Lancer, bouton Reprendre, ID du run.
    Si la page se deconnecte, seul ce suivi s'arrete : le run continue."""
    derniere_sortie = sortie_initiale
    yield derniere_sortie
    resultat = None
    vus = 0
    debut_etape = time.monotonic()
    while True:
        nouveaux, termine = run.attendre(vus, INTERVALLE_RAFRAICHISSEMENT)
        vus += len(nouveaux)
        for noeud, etat in nouveaux:
            resultat = dict(etat, _en_cours=noeud)
            debut_etape = time.monotonic()
            if noeud == "echec":
                continue  # le yield final ci-dessous affiche directement l'echec
            derniere_sortie = (construire_rapport_detaille(resultat, sections_choisies),
                               _user_stories_json(resultat), resultat, *_boutons(False), resultat["id_run"])
            yield derniere_sortie
        if termine:
            break
        if not nouveaux:
            texte = f"{derniere_sortie[0]}\n\n⏱ Etape suivante en cours depuis {_duree(time.monotonic() - debut_etape)}"
            yield (texte, *derniere_sortie[1:])

    if run.exception:
        raise run.exception
    if resultat is None:
        yield ("❌ Le run s'est arrete sans produire de resultat (voir logs/pipeline.log).",
               gr.update(), gr.update(), *_boutons(True), run.id_run)
        return
    resultat.pop("_en_cours")
    yield (construire_rapport_detaille(resultat, sections_choisies), _user_stories_json(resultat),
           resultat, *_boutons(True), resultat["id_run"])


def lancer_pipeline_complet(titre, description, utilisateurs, fonctionnalites, structure, sections_choisies):
    erreur_validation = valider_besoin(titre, description, utilisateurs, fonctionnalites, structure)
    if erreur_validation:
        yield f"❌ Entree refusee : {erreur_validation}", "{}", None, *_boutons(True), ""
        return

    besoin = collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure)
    yield from _lancer(besoin, sections_choisies)


def _lancer(besoin: BesoinUtilisateur, sections_choisies):
    run = _demarrer_run(executer_pipeline_en_direct(besoin), titre=besoin.titre_projet)
    if run is None:
        yield _message_run_deja_en_cours()
        return
    yield from _suivre_dans_la_vue(
        run, sections_choisies,
        ("⏳ Pipeline lance — Product Owner Agent en cours...", "{}", None, *_boutons(False), ""),
    )


def reprendre_pipeline(id_run, sections_choisies):
    """Reprend un run qui a plante, a partir de l'etape qui a plante. L'ID est
    rempli automatiquement apres chaque run ; il peut aussi etre colle a la main
    (ex : apres un redemarrage de l'application, il figure dans logs/pipeline.log)."""
    id_run = (id_run or "").strip()
    try:
        etape = ", ".join(point_de_reprise(id_run).next)
    except RepriseImpossible as e:
        yield f"⚠️ Reprise impossible : {e}", gr.update(), gr.update(), *_boutons(True), id_run
        return
    run = _demarrer_run(reprendre_pipeline_en_direct(id_run), id_run)
    if run is None:
        yield _message_run_deja_en_cours()
        return
    yield from _suivre_dans_la_vue(
        run, sections_choisies,
        (f"⏳ Reprise du run {id_run} a l'etape {etape}...", gr.update(), gr.update(), *_boutons(False), id_run),
    )


def rejouer_pipeline(id_run, etape, sections_choisies):
    """Rejoue un run deja termine a partir de l'etape choisie, apres une
    modification d'un agent : les etapes precedentes sont reprises des
    sauvegardes (pas refaites, pas repayees)."""
    id_run = (id_run or "").strip()
    noeud = ETAPES_REJOUABLES.get(etape)
    if not noeud:
        yield "⚠️ Choisis l'etape a partir de laquelle rejouer.", gr.update(), gr.update(), *_boutons(True), id_run
        return
    try:
        point_de_rejeu(id_run, noeud)
    except RepriseImpossible as e:
        yield f"⚠️ Rejeu impossible : {e}", gr.update(), gr.update(), *_boutons(True), id_run
        return
    run = _demarrer_run(rejouer_pipeline_en_direct(id_run, noeud), id_run)
    if run is None:
        yield _message_run_deja_en_cours()
        return
    yield from _suivre_dans_la_vue(
        run, sections_choisies,
        (f"⏳ Rejeu du run {id_run} a partir de l'etape {etape}...", gr.update(), gr.update(), *_boutons(False), id_run),
    )


def suivre_run_actif(sections_choisies):
    """A l'ouverture (ou au rechargement) de la page : se rattache au run en
    cours, ou affiche le resultat du dernier run, avec son ID pre-rempli."""
    run = _run_actif
    if run is None or run.termine:
        # « Run en cours » montre seulement un run qui tourne : un run termine
        # se retrouve dans « Runs existants ». Relancer reste grise tant
        # qu'aucun run n'est choisi.
        yield gr.update(), gr.update(), gr.update(), gr.update(interactive=True), gr.update(), gr.update()
        return
    yield from _suivre_dans_la_vue(
        run, sections_choisies,
        (f"⏳ Reconnexion au run {run.id_run or '(en cours de demarrage)'}...",
         gr.update(), gr.update(), *_boutons(run.termine), run.id_run),
    )


def rafraichir_affichage(sections_choisies, resultat):
    if not resultat:
        return "Lance d'abord le pipeline (bouton \"Lancer le pipeline\") — rien a afficher pour l'instant."
    return construire_rapport_detaille(resultat, sections_choisies)


# --- Barre d'etapes (au-dessus du formulaire) ---
# (cle du noeud, libelle affiche, cle de l'etat remplie quand l'etape est terminee)
ETAPES_BARRE = [
    ("po", "Product Owner", "user_stories"),
    ("architect", "Architect", "architecture"),
    ("test_agent", "Test Agent", "plan_tests"),
    ("developer", "Developer", "sortie_dev"),
    ("qa_backend", "QA Backend", "rapport_backend"),
    ("frontend", "Frontend", "sortie_frontend"),
    ("qa_frontend", "QA Frontend", "rapport_frontend"),
    ("dockerization", "Dockerization", "rapport_dockerisation"),
    ("validation_docker", "Validation Docker", "rapport_validation_docker"),
    ("securite", "Sécurité", "rapport_securite"),
    ("generation_e2e", "Agent E2E", "plan_e2e"),
    ("e2e", "Tests E2E", "rapport_e2e"),
]
# Etape d'echec final (cle "etape" de l'etat) -> noeud du controle concerne
ETAPE_ECHEC_VERS_NOEUD = {"backend": "qa_backend", "frontend": "qa_frontend", "docker": "validation_docker",
                          "securite": "securite", "e2e": "e2e"}
STYLES_ETAT = {
    "ok": ("#ECFDF5", "#10B981", "#047857", "✓ "),
    "en_cours": ("#FFF7ED", "#F97316", "#C2410C", "⏳ "),
    "ko": ("#FEF2F2", "#EF4444", "#B91C1C", "✗ "),
    "attention": ("#FEFCE8", "#EAB308", "#854D0E", "! "),
    "attente": ("#F9FAFB", "#D1D5DB", "#9CA3AF", ""),
}


# Noeud de correction -> etape de la barre (son controle) : un run arrete avant une
# correction reprendra sur ce controle
CORRECTION_VERS_CONTROLE = {"correction_backend": "QA Backend", "correction_frontend": "QA Frontend",
                            "correction_docker": "Validation Docker", "correction_securite": "Sécurité",
                            "correction_e2e": "Tests E2E"}


def etats_des_etapes(resultat) -> list[tuple[str, str, str]]:
    """Pour chaque etape : (libelle, etat, detail). etat parmi ok, en_cours, ko,
    attention, attente. Calcule uniquement a partir du resultat du pipeline."""
    if not resultat:
        return [(libelle, "attente", "") for _, libelle, _ in ETAPES_BARRE]
    en_cours = bool(resultat.get("_en_cours"))
    plantage = resultat.get("etape") if resultat.get("erreur") else None
    echec_final = None
    if not en_cours and not resultat.get("succes") and not plantage:
        echec_final = ETAPE_ECHEC_VERS_NOEUD.get(resultat.get("etape"))

    etapes, actif_trouve = [], False
    for noeud, libelle, cle in ETAPES_BARRE:
        valeur = resultat.get(cle)
        etat, detail = "attente", ""
        if noeud == plantage:
            etat, detail = "ko", "a preciser" if resultat.get("demande_a_preciser") else "plantage"
        elif (noeud == "securite" and valeur is None
              and (resultat.get("plan_e2e") is not None or resultat.get("_depart") in ("generation_e2e", "e2e"))):
            detail = "run d'avant l'Agent Sécurité"  # run lance avant cette etape : rien a afficher
        elif valeur is not None:
            etat = "ok"
            if noeud == "test_agent":
                detail = f"{len(valeur.cas)} cas" + (" · revises" if resultat.get("tests_revises") else "")
            elif noeud == "qa_backend":
                detail = f"{valeur.tests_passes}/{valeur.tests_passes + valeur.tests_echoues}"
            elif noeud == "generation_e2e":
                if valeur.active:
                    detail = f"{len(valeur.scenarios)} scenarios"
                else:
                    etat, detail = "attention", "non effectue"
            elif noeud == "e2e":
                # Un scenario encore en echec apres les corrections ne fait pas echouer le run
                if not valeur.docker_disponible:
                    etat, detail = "attention", "non effectues"
                else:
                    detail = f"{valeur.reussis}/{valeur.total}"
                    tentative = resultat.get("tentative_e2e", 1)
                    if (not valeur.succes and en_cours and valeur.echecs and not valeur.erreur_environnement
                            and tentative < MAX_TENTATIVES):
                        etat, detail = "en_cours", f"correction · tentative {tentative}/{MAX_TENTATIVES}"
                        actif_trouve = True
                    elif not valeur.succes and noeud == echec_final and valeur.erreur_environnement:
                        etat, detail = "ko", "machine"
                    elif not valeur.succes or getattr(valeur, "ignores", None):
                        etat = "attention"  # en echec, ou des scenarios n'ont rien verifie
            if noeud == "securite":
                detail = _resume_controles([c for c in valeur.controles if "(IA)" not in c.nom])
                bilan = bilan_revue(resultat)
                # « ! » seulement s'il reste quelque chose a regarder : une remarque a decider, ou
                # un avertissement sans IA. Toutes les remarques decidees : la Securite est faite (vert)
                if valeur.succes and (bilan["a_decider"] or bilan["sans_ia"]):
                    etat = "attention"
                if resultat.get("_a_decider"):
                    etat, detail = "en_cours", f"⏸ {len(a_decider(valeur))} remarque(s) à décider"
            if noeud in ("qa_backend", "qa_frontend", "validation_docker", "securite") and not valeur.succes:
                tentative = resultat.get(
                    {"qa_backend": "tentative_backend", "qa_frontend": "tentative_frontend",
                     "validation_docker": "tentative_docker", "securite": "tentative_securite"}[noeud], 1)
                if noeud == "validation_docker" and not valeur.docker_disponible:
                    etat, detail = "attention", "non effectuee"
                elif noeud == echec_final or not en_cours:
                    etat = "ko"
                    detail = "machine" if getattr(valeur, "erreur_environnement", False) else f"echec {tentative}/{MAX_TENTATIVES}"
                else:
                    etat, detail = "en_cours", f"correction · tentative {tentative}/{MAX_TENTATIVES}"
                    actif_trouve = True
        elif en_cours and not plantage and not actif_trouve:
            etat, actif_trouve = "en_cours", True
        etapes.append((libelle, etat, detail))
    if not en_cours and not plantage and (resultat.get("_arrete") or resultat.get("_interrompu")):
        # Run arrete : l'etape ou il reprendra est marquee « arret ici » (le controle dont
        # la correction n'a pas demarre, sinon la premiere etape pas encore faite)
        controle = CORRECTION_VERS_CONTROLE.get(resultat.get("_interrompu"))
        for i, (libelle, etat, detail) in enumerate(etapes):
            if (controle and libelle == controle) or (not controle and etat == "attente"):
                etapes[i] = (libelle, "attention", "arrêt ici")
                break
    return etapes


def barre_etapes(resultat) -> str:
    """HTML de la barre d'etapes affichee au-dessus du formulaire."""
    if not resultat:
        return ""
    puces = []
    for libelle, etat, detail in etats_des_etapes(resultat):
        fond, bord, texte, icone = STYLES_ETAT[etat]
        suffixe = f" · {detail}" if detail else ""
        puces.append(
            f'<span style="display:inline-block;margin:3px 0;padding:6px 10px;border-radius:8px;'
            f'border:1.5px solid {bord};background:{fond};color:{texte};font-weight:600;font-size:13px">'
            f"{icone}{libelle}{suffixe}</span>")
    if resultat.get("_en_cours"):
        statut = "en cours"
    elif resultat.get("succes"):
        statut = "termine avec succes"
    else:
        statut = "arrete"
    titre = f"Run <b>{resultat.get('id_run', '')}</b> — {statut}"
    fleche = '<span style="color:#9CA3AF;margin:0 4px">→</span>'
    return (f'<div style="border:1px solid #E5E7EB;border-radius:10px;padding:10px 12px">'
            f'<div style="font-size:13px;color:#4B5563;margin-bottom:4px">{titre}</div>'
            f"{fleche.join(puces)}</div>")


# --- Interface : onglets « Run en cours » et « Runs existants » ---
COLONNES_HISTORIQUE = ["Projet", "Date", "Résultat", "Arrêté à"]
ETAPES_ECHEC_LISIBLES = {"backend": "QA Backend", "frontend": "QA Frontend", "docker": "Validation Docker",
                         "securite": "Sécurité",
                         "docker (machine)": "Validation Docker (machine)", "e2e": "Tests E2E",
                         "e2e (machine)": "Tests E2E (machine)",
                         "docker (non effectuee)": "Validation Docker (Docker non joignable)",
                         "e2e (non effectues)": "Tests E2E (Docker non joignable)"}
COULEURS_STATUT = {"A APPROUVER": ("#FFF7ED", "#C2410C"), "A DECIDER": ("#FFF7ED", "#C2410C"), "ECHECS E2E": ("#FFFBEB", "#B45309"), "VALIDATION INCOMPLETE": ("#FFFBEB", "#B45309"),
                   "BLOCAGE MACHINE": ("#F5F3FF", "#6D28D9"), "SUCCES": ("#ECFDF5", "#047857"), "ECHEC": ("#FEF2F2", "#B91C1C"),
                   "PLANTAGE": ("#FEF2F2", "#B91C1C"), "INTERROMPU": ("#FFF7ED", "#C2410C"),
                   "EN COURS": ("#FFF7ED", "#C2410C"), "A PRECISER": ("#FFFBEB", "#B45309")}
MESSAGES_ETAPE = {
    "Product Owner": "Le Product Owner transforme la demande en user stories.",
    "Architect": "L'Architect choisit les technologies et l'organisation du code.",
    "Test Agent": "Le Test Agent ecrit le plan de test et les tests, avant le code.",
    "Developer": "Le Developer ecrit le backend pour faire passer les tests.",
    "QA Backend": "Le QA lance les tests du backend.",
    "Frontend": "Le Frontend Agent ecrit l'interface (HTML, CSS, JavaScript).",
    "QA Frontend": "Le QA verifie le frontend.",
    "Dockerization": "Le Dockerization Agent ecrit le Dockerfile et le docker-compose.",
    "Validation Docker": "Le Docker Validation Agent construit et demarre l'application pour verifier qu'elle marche.",
    "Sécurité": "L'Agent Securite cherche, sans IA, les failles du code, des bibliotheques, des secrets et de Docker.",
    "Agent E2E": "L'Agent E2E ecrit des scenarios qui utilisent l'application comme un vrai utilisateur (API et navigateur).",
    "Tests E2E": "AutoDev demarre l'application et joue les scenarios E2E (API et navigateur Chromium).",
}
CORRECTEURS = {"QA Backend": "le Developer corrige le code",
               "QA Frontend": "le Frontend Agent corrige l'interface",
               "Validation Docker": "le Dockerization Agent corrige la configuration",
               "Sécurité": "chaque probleme part vers l'agent qui a ecrit le fichier (Developer, Frontend "
                           "ou Dockerization Agent)",
               "Tests E2E": "chaque scenario part vers celui qui peut le corriger (Agent E2E, Developer "
                            "ou Frontend Agent)"}
# Sections repliables (<details>) : le suivi du run est redessine toutes les 5 s,
# ce qui refermait les sections ouvertes (User stories, Plan de test...). Ce script
# retient les sections ouvertes (par leur titre) et les rouvre apres chaque mise a jour.
HEAD_AUTODEV = """<script>
(() => {
  if (window.__autodevSectionsGardees) return;
  window.__autodevSectionsGardees = true;
  const ouvertes = new Set(), fermees = new Set();
  const cle = (d) => {
    if (d.dataset.cle) return d.dataset.cle;
    const s = d.querySelector(':scope > summary');
    return s ? s.textContent.trim().replace(/\\s*\\(\\d+\\)\\s*$/, '') : '';
  };
  document.addEventListener('toggle', (e) => {
    const d = e.target;
    if (!(d instanceof HTMLDetailsElement) || !cle(d)) return;
    if (d.open) { ouvertes.add(cle(d)); fermees.delete(cle(d)); }
    else { ouvertes.delete(cle(d)); fermees.add(cle(d)); }
  }, true);
  const rouvrir = () => document.querySelectorAll('details').forEach((d) => {
    if (!d.open && ouvertes.has(cle(d))) d.open = true;
    else if (d.open && fermees.has(cle(d))) d.open = false;
  });
  // Clic sur une etape de la barre : sa carte s'ouvre
  document.addEventListener('click', (e) => {
    const lien = e.target.closest && e.target.closest('a[href^="#etape-"]');
    if (!lien) return;
    const carte = document.getElementById(lien.getAttribute('href').slice(1));
    if (carte instanceof HTMLDetailsElement) { carte.open = true; ouvertes.add(cle(carte)); fermees.delete(cle(carte)); }
  }, true);
  new MutationObserver(rouvrir).observe(document.documentElement, {childList: true, subtree: true});
})();
</script>
<script>
(() => {
  // AutoDev redemarre (docker compose up -d, mise a jour) : la page ouverte avant ne
  // marche plus (bandeau « Erreur » sans explication). On le detecte et on le dit.
  if (window.__autodevRedemarrage) return;
  window.__autodevRedemarrage = true;
  let premier = null, panne = false;
  const bandeau = (texte) => {
    let b = document.getElementById('autodev-redemarrage');
    if (!b) {
      b = document.createElement('div');
      b.id = 'autodev-redemarrage';
      b.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:9999;padding:12px 16px;'
        + 'background:#FEF3C7;color:#92400E;border-bottom:1px solid #F59E0B;font:15px sans-serif;text-align:center';
      document.body.appendChild(b);
    }
    b.innerHTML = texte + ' <button onclick="location.reload()" style="margin-left:10px;padding:4px 12px;'
      + 'border:1px solid #92400E;border-radius:6px;background:#FFF;color:#92400E;cursor:pointer">Recharger la page</button>';
  };
  const verifier = async () => {
    try {
      const r = await fetch(new URL('config', location.href), {cache: 'no-store', credentials: 'same-origin'});
      if (r.status === 401 || r.status === 403) {
        bandeau('AutoDev a redémarré : recharge la page (il faudra peut-être te reconnecter).');
        return;
      }
      if (!r.ok) return;
      const id = (await r.json()).app_id;
      if (premier === null) premier = id;
      else if (id !== premier) bandeau('AutoDev a redémarré : cette page ne peut plus lancer ni suivre de run.');
      else if (panne) { panne = false; const b = document.getElementById('autodev-redemarrage'); if (b) b.remove(); }
    } catch (e) {
      panne = true;
      bandeau('AutoDev ne répond plus (arrêté ou en train de redémarrer). Attends quelques secondes.');
    }
  };
  verifier();
  setInterval(verifier, 10000);
})();
(() => {
  // Points d'arret : un clic sur une etape de la barre (run en cours) garde l'etape
  // dans window.__autodevPoint, puis clique le bouton cache #bouton-point-arret, dont
  // l'evenement envoie cette etape a l'application.
  if (window.__autodevPointsArret) return;
  window.__autodevPointsArret = true;
  document.addEventListener('click', (e) => {
    const etape = e.target.closest('[data-point-arret]');
    if (!etape) return;
    e.preventDefault();
    const bouton = document.querySelector('#bouton-point-arret');
    if (!bouton) return;
    window.__autodevPoint = etape.dataset.pointArret;
    bouton.click();
  }, true);
})();
(() => {
  // Boutons des user stories a approuver (Refuser, Modifier, Annuler, Retirer) : meme principe
  if (window.__autodevActionsUS) return;
  window.__autodevActionsUS = true;
  document.addEventListener('click', (e) => {
    const ligne = e.target.closest('[data-us-action]');
    if (!ligne) return;
    e.preventDefault();
    const bouton = document.querySelector('#bouton-action-us');
    if (!bouton) return;
    window.__autodevActionUS = ligne.dataset.usAction;
    bouton.click();
  }, true);
})();
(() => {
  // Remarques de securite de Claude : « Envoyer au Developer » (apres confirmation) ou
  // « Ignorer » (avec une raison) ; meme principe que les autres boutons
  if (window.__autodevActionsRemarque) return;
  window.__autodevActionsRemarque = true;
  document.addEventListener('click', (e) => {
    const b = e.target.closest('[data-remarque-action]');
    if (!b) return;
    e.preventDefault();
    const [action, run, id] = b.dataset.remarqueAction.split('|');
    let note = '';
    if (action === 'choisir-envoyer' || action === 'choisir-ignorer') {
      if (action === 'choisir-ignorer' && !b.textContent.startsWith('✓')) {
        const raison = prompt('Pourquoi ignorer ' + id + ' ? (ex : faux problème, casse le https local)');
        if (raison === null) return;
        note = raison;
      }
      const bouton = document.querySelector('#bouton-action-remarque');
      if (!bouton) return;
      window.__autodevActionRemarque = [action === 'choisir-envoyer' ? 'choix_envoyee' : 'choix_ignoree', run, id, note].join('|');
      bouton.click();
      return;
    }
    if (action === 'envoyer') {
      if (!confirm('Envoyer ' + id + ' au Developer ? Claude corrige le code, puis les tests sont relancés (quelques minutes).')) return;
    } else {
      const raison = prompt('Pourquoi ignorer ' + id + ' ? (ex : faux problème, casse le https local)');
      if (raison === null) return;
      note = raison;
    }
    const bouton = document.querySelector('#bouton-action-remarque');
    if (!bouton) return;
    window.__autodevActionRemarque = [action === 'envoyer' ? 'envoyee' : 'ignoree', run, id, note].join('|');
    bouton.click();
  }, true);
})();
(() => {
  // Boutons des lignes de la file d'attente (Retirer, Remettre) : meme principe
  if (window.__autodevActionsFile) return;
  window.__autodevActionsFile = true;
  document.addEventListener('click', (e) => {
    const ligne = e.target.closest('[data-file-action]');
    if (!ligne) return;
    e.preventDefault();
    const bouton = document.querySelector('#bouton-action-file');
    if (!bouton) return;
    window.__autodevActionFile = ligne.dataset.fileAction;
    bouton.click();
  }, true);
})();
</script>"""


# Style de la page (passe a demo.launch : Gradio 6)
CSS_AUTODEV = """
.carte { background: #FFFFFF !important; border: 1px solid #E5E7EB !important;
         border-radius: 12px !important; padding: 14px !important; gap: 10px !important; }
.carte .prose, .carte .prose * { color: #374151 !important; }
.suivi-run { gap: 6px !important; }
#point-arret, #bouton-point-arret, #action-file, #bouton-action-file, #action-us, #bouton-action-us,
#action-remarque, #bouton-action-remarque { display: none !important; }
.barre-arret { align-items: flex-end !important; }
/* les cartes du suivi (gr.HTML) sont en retrait de 12 px : les questions s'alignent dessus, decalees de 24 px */
.sous-po { margin-left: 36px !important; margin-right: 12px !important; box-sizing: border-box !important;
           width: calc(100% - 48px) !important; min-width: 0 !important; }
button.sous-po { width: auto !important; align-self: flex-start; padding: 10px 20px !important; }
.carte.questions-po { border: 2px solid #C2410C !important; }
.table-runs, .table-runs * { font-family: var(--font) !important; }
.table-runs td { font-size: 14px !important; overflow-wrap: anywhere; }
.table-runs table { table-layout: fixed !important; width: 100% !important; }
.table-runs th { background: #F9FAFB !important; color: #6B7280 !important; font-size: 13px !important; }
"""
COULEURS_PRIORITE = {"haute": ("#FEF2F2", "#B91C1C"), "moyenne": ("#FFF7ED", "#C2410C"), "basse": ("#F1F5F9", "#475569")}


def _e(texte) -> str:
    """Texte echappe pour le HTML (les sorties des agents viennent d'une IA)."""
    return html.escape(str(texte))


# ---------- Historique ----------

# Filtres de « Runs existants » : libelle -> debut du statut (None : tous les runs)
FILTRES_RUNS = {"Tous": None, "À approuver": "A APPROUVER", "Succès": "SUCCES", "Incomplet": "VALIDATION INCOMPLETE", "Échecs E2E": "ECHECS E2E",
                "Échec": "ECHEC", "Blocage machine": "BLOCAGE MACHINE", "Plantage": "PLANTAGE",
                "Interrompu": "INTERROMPU", "En cours": "EN COURS"}


def _sans_accents(texte) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", str(texte or ""))
                   if not unicodedata.combining(c)).lower()


def runs_pour_tableau(filtre: str = "Tous", recherche: str = "") -> tuple[list[list[str]], list[str]]:
    """Lignes du tableau (Projet, Date, Resultat, Arret a) et ID de chaque ligne,
    du run le plus recent au plus ancien. filtre : un libelle de FILTRES_RUNS ;
    recherche : un morceau du nom du projet (sans tenir compte des accents)."""
    lignes, ids = [], []
    actif = _run_actif.id_run if run_en_cours() else None
    debut = FILTRES_RUNS.get(filtre)
    cherche = _sans_accents(recherche).strip()
    for run in historique_runs():
        etape = run["etape"]
        arret = ETAPES_ECHEC_LISIBLES.get(etape) or LIBELLES_NOEUDS.get(etape, etape) or "—"
        statut = run["statut"] + (" · archivé" if run["archive"] else "")
        if run["id_run"] == actif:
            statut, arret = "EN COURS", "—"
        if debut and statut.split(" · ")[0] != debut:  # statut exact, « · archivé » ignore
            continue
        if cherche and cherche not in _sans_accents(run["titre"]):
            continue
        lignes.append([run["titre"], run["date"], statut, arret])
        ids.append(run["id_run"])
    return lignes, ids


def _pastille_statut(statut) -> str:
    fond, texte = next((c for nom, c in COULEURS_STATUT.items() if str(statut).startswith(nom)),
                       ("#F3F4F6", "#374151"))
    return (f'<span style="padding:2px 10px;border-radius:9px;background:{fond};color:{texte};'
            f'font-weight:700;font-size:12px">{_e(statut)}</span>')


def tableau_runs(lignes):
    """Lignes du tableau, avec le resultat en pastille de couleur."""
    return [[projet, date, _pastille_statut(statut), arret] for projet, date, statut, arret in lignes]


def actualiser_runs(filtre: str = "Tous", recherche: str = ""):
    lignes, ids = runs_pour_tableau(filtre, recherche)
    return tableau_runs(lignes), ids


# ---------- Application generee : liens et plan de test ----------

def _fichiers_du_run(resultat) -> Path | None:
    """Dossier de sortie du run, s'il contient bien SES fichiers (pas archives)."""
    if not resultat:
        return None
    dossier = Path(resultat.get("dossier_docker", "output"))
    marqueur = dossier / FICHIER_ID_RUN
    if not marqueur.exists() or marqueur.read_text().strip() != resultat.get("id_run"):
        return None
    return dossier


def _ports_publies(compose: str) -> dict[int, int]:
    """{port du conteneur: port de la machine} lus dans docker-compose.yml."""
    return {int(cible): int(hote) for hote, cible in re.findall(r"[\"']?(\d{2,5}):(\d{2,5})[\"']?", compose)}


def liens_application(resultat) -> str:
    """Liens vers l'application generee par ce run (si ses fichiers sont dans output/)."""
    dossier = _fichiers_du_run(resultat)
    if dossier is None or not resultat.get("succes") or not (dossier / "docker-compose.yml").exists():
        return ""
    ports = _ports_publies((dossier / "docker-compose.yml").read_text(encoding="utf-8", errors="replace"))
    liens = []
    if 80 in ports:
        liens.append(("Ouvrir l'application", f"http://localhost:{ports[80]}"))
    if 8000 in ports:
        liens.append(("Ouvrir l'API", f"http://localhost:{ports[8000]}/docs"))
    if not liens:
        return ""
    boutons = "".join(
        f'<a href="{url}" target="_blank" style="flex:1;text-align:center;padding:9px;border-radius:8px;'
        f'border:1.5px solid #4F46E5;background:#EEF2FF;color:#4F46E5;font-weight:600;text-decoration:none">'
        f'{texte} ↗<br><span style="font-weight:400;font-size:12px">{url.split("//")[1]}</span></a>'
        for texte, url in liens)
    return ('<div style="font-size:13px;color:#4B5563;margin:2px 0 6px">Application generee par ce run '
            '<span style="color:#9CA3AF">(a lancer avant : docker compose up -d dans output)</span></div>'
            f'<div style="display:flex;gap:10px">{boutons}</div>')


def plan_de_test_du_run(resultat):
    """Bouton de telechargement du plan de test ecrit par le Test Agent."""
    dossier = _fichiers_du_run(resultat)
    plan = Path(resultat.get("dossier_backend", "")) / "PLAN_DE_TEST.md" if dossier else None
    if plan is not None and plan.exists():
        return gr.update(value=str(plan), visible=True)
    return gr.update(visible=False)


# ---------- Fichiers du run a telecharger ----------

# Jamais dans un zip : secrets, dependances installees, caches
EXCLUS_DU_ZIP = {"node_modules", "__pycache__", ".venv", "venv", ".pytest_cache", ".git"}


def _secret(nom: str) -> bool:
    """.env, .env.local... sont des secrets ; .env.example n'en contient pas."""
    return nom == ".env" or (nom.startswith(".env.") and nom != ".env.example")


def _dossier_du_run_ou_archive(resultat) -> Path | None:
    """Dossier des fichiers du run : output/ s'il est encore a lui, sinon son archive."""
    dossier = _fichiers_du_run(resultat)
    if dossier is not None:
        return dossier
    id_run = (resultat or {}).get("id_run")
    archive = Path(DOSSIER_ARCHIVES) / id_run if id_run else None
    return archive if archive is not None and archive.is_dir() else None


def _zipper(source: Path, cible: Path, sous_dossiers: list[str] | None = None) -> Path | None:
    """Zip de source (ou de ses sous-dossiers choisis), sans secrets ni dependances."""
    import zipfile
    racines = [source / s for s in sous_dossiers] if sous_dossiers else [source]
    fichiers = [f for r in racines if r.exists() for f in ([r] if r.is_file() else sorted(r.rglob("*")))
                if f.is_file() and not _secret(f.name)
                and not EXCLUS_DU_ZIP.intersection(f.relative_to(source).parts)]
    if not fichiers:
        return None
    cible.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(cible, "w", zipfile.ZIP_DEFLATED) as z:
        for f in fichiers:
            z.write(f, f.relative_to(source))
    return cible


def _json_de(objet) -> str:
    if hasattr(objet, "model_dump_json"):
        return objet.model_dump_json(indent=2)
    import json
    return json.dumps(objet, ensure_ascii=False, indent=2, default=str)


def fichiers_du_run(resultat):
    """Boutons « Telecharger » du run choisi : user stories, architecture,
    code genere (zip sans .env) et preuves E2E (captures, videos, rapport).
    Un bouton n'apparait que si son fichier existe."""
    cache = Path(tempfile.gettempdir()) / "autodev_telechargements"
    id_run = (resultat or {}).get("id_run") or "run"
    sortie = cache / re.sub(r"[^\w.-]", "_", id_run)
    fichiers = [None, None, None, None]
    if resultat:
        for i, (cle, nom) in enumerate((("user_stories", "user_stories.json"), ("architecture", "architecture.json"))):
            if resultat.get(cle):
                sortie.mkdir(parents=True, exist_ok=True)
                (sortie / nom).write_text(_json_de(resultat[cle]), encoding="utf-8")
                fichiers[i] = sortie / nom
        dossier = _dossier_du_run_ou_archive(resultat)
        if dossier is not None:
            fichiers[2] = _zipper(dossier, sortie / f"code_{sortie.name}.zip")
            fichiers[3] = _zipper(dossier / "e2e", sortie / f"preuves_e2e_{sortie.name}.zip",
                                  ["etapes", "captures", "rapport_e2e.json"])
    return tuple(gr.update(value=str(f), visible=True) if f else gr.update(value=None, visible=False)
                 for f in fichiers)


# ---------- Etat d'un run, en mots ----------

def run_en_cours() -> bool:
    return _run_actif is not None and not _run_actif.termine


def statut_du_run(resultat) -> str:
    if not resultat:
        return ""
    if resultat.get("_en_cours"):
        return "EN COURS"
    if resultat.get("_a_approuver"):
        return "A APPROUVER"
    if resultat.get("_a_decider"):
        return "A DECIDER"
    if resultat.get("demande_a_preciser"):
        return "A PRECISER"
    if resultat.get("erreur"):
        return "PLANTAGE"
    if resultat.get("_arrete") or resultat.get("_interrompu"):
        return "INTERROMPU"  # arret demande, ou application fermee pendant le run
    if resultat.get("succes"):
        if etapes_non_effectuees(resultat):
            return "VALIDATION INCOMPLETE"
        if getattr(resultat.get("rapport_e2e"), "echecs", None):
            return "ECHECS E2E"
        return "SUCCES"
    if any(getattr(resultat.get(cle), "erreur_environnement", False)
           for cle in ("rapport_validation_docker", "rapport_e2e")):
        return "BLOCAGE MACHINE"
    return "ECHEC"


def message_en_ce_moment(resultat) -> str:
    """Une phrase : ce que fait AutoDev en ce moment, ou ce qu'il faut faire."""
    if not resultat:
        return "Aucun run en cours. Lance un projet dans « Nouveau projet »."
    statut = statut_du_run(resultat)
    if statut == "SUCCES":
        return "Termine : l'application est prete dans output/ (backend, frontend, Docker et plan de test)."
    if statut == "INTERROMPU":
        suivante = _libelle_etape(resultat.get("_interrompu"))
        if run_archive(resultat):
            return ("Ce run a été arrêté, puis un run plus récent a remplacé output/ : il ne peut plus être "
                    "repris. « Relancer comme nouveau projet » (onglet « Runs existants ») le refait.")
        if resultat.get("_arrete"):
            return (f"Arrêté à ta demande après « {_libelle_etape(resultat['_arrete'])} » : rien de ce qui est fait "
                    "n'est perdu. Corrige ce que tu veux (règles d'un agent, clé, machine), puis clique sur "
                    f"« Reprendre à « {suivante} » », en haut de « Run en cours » (ou, dans « Runs existants », "
                    "« Relancer à partir de : La ou il s'est arrete »).")
        return (f"Le run s'est arrêté avant « {suivante} » (arrêt demandé, ou application fermée pendant le run). "
                f"« Reprendre à « {suivante} » », en haut de « Run en cours » (ou « Relancer à partir de : La ou il "
                "s'est arrete » dans « Runs existants »), le reprend sans refaire les étapes déjà faites.")
    if statut == "A APPROUVER":
        stories = getattr(resultat.get("user_stories"), "user_stories", None) or []
        questions = getattr(resultat.get("user_stories"), "questions", None) or []
        if questions:
            n = len(questions[:MAX_QUESTIONS])
            return (f"Le Product Owner a écrit {len(stories)} user stories et te pose {n} question(s), sur des "
                    f"choix que ta demande ne précisait pas. Clique sur « Répondre aux {n} question(s) », sous "
                    "sa carte, réponds en un clic, puis valide : aucun code n'est écrit avant.")
        return (f"Le Product Owner a écrit {len(stories)} user stories, sans question. Relis-les (carte "
                "« Product Owner »), puis « Relire et approuver », sous sa carte : aucun code n'est écrit avant.")
    if statut == "A DECIDER":
        n = len(a_decider(resultat.get("rapport_securite")))
        return (f"Claude a fait {n} remarque(s) de sécurité qui attendent ton choix. Ouvre « Voir le détail » "
                "de la carte Sécurité : « Envoyer au Developer » ou « Ignorer » pour chacune, puis « Valider mes "
                "choix et continuer ». Le run reprend ensuite (corrections, puis Agent E2E et Tests E2E).")
    if statut == "VALIDATION INCOMPLETE" and etapes_non_effectuees(resultat) == ["interface"]:
        return ("Termine, mais les scenarios d'interface n'ont pas ete joues : le navigateur n'est pas installe "
                "dans l'image AutoDev (seuls les scenarios API ont ete lances). Reconstruis l'image AutoDev, "
                "puis relance a partir de « Tests E2E ».")
    if statut == "VALIDATION INCOMPLETE":
        return ("Termine, mais l'application n'a ete ni demarree ni testee de bout en bout : Docker n'etait pas "
                "joignable (Validation Docker et tests E2E non effectues). Demarre AutoDev avec "
                "docker-compose.validation.yml, puis Relancer a partir de « Validation Docker ».")
    if statut == "ECHECS E2E":
        rapport = resultat["rapport_e2e"]
        return (f"Termine, mais {len(rapport.echecs)} scenario(s) E2E echouent encore apres toutes les "
                f"corrections ({rapport.reussis}/{rapport.total} reussis, en echec : "
                f"{', '.join(e.id for e in rapport.echecs)}). Le code est dans output/ : ouvre la carte "
                "« Tests E2E » pour voir pourquoi, corrige la cause, puis relance a partir de « Tests E2E ».")
    if statut == "A PRECISER":
        analyse = resultat["demande_a_preciser"]
        if analyse.scenarios:
            pistes = "plusieurs applications possibles : " + " ; ".join(sc.titre_projet for sc in analyse.scenarios)
        else:
            pistes = "questions du Product Owner : " + " ".join(analyse.questions)
        return ("La demande est trop floue pour lancer le developpement (aucun code genere). "
                f"{pistes[:1].upper() + pistes[1:]}. Cree un nouveau projet plus precis dans « Nouveau projet ».")
    if statut == "PLANTAGE":
        etape = LIBELLES_NOEUDS.get(resultat.get("etape"), resultat.get("etape"))
        if run_archive(resultat):
            return (f"{etape} a plante : {resultat.get('erreur')}. Ce run est archive (un run plus recent a "
                    "remplace output/) : regle le probleme, puis « Relancer comme nouveau projet » "
                    "(onglet « Runs existants »).")
        return (f"{etape} a plante : {resultat.get('erreur')}. Regle le probleme, puis clique sur Relancer "
                "(onglet « Runs existants ») : les etapes reussies ne sont pas refaites.")
    etats = etats_des_etapes(resultat)
    if statut in ("ECHEC", "BLOCAGE MACHINE"):
        for libelle, etat, detail in etats:
            if etat == "ko":
                if detail == "machine":
                    return (f"Probleme sur la machine a l'etape {libelle} (ex : port occupe). "
                            "Regle-le, puis clique sur Relancer.")
                return f"Echec a l'etape {libelle} apres toutes les corrections. Reformule la demande, puis relance."
        return "Le run s'est arrete."
    for libelle, etat, detail in etats:
        if etat == "en_cours":
            fin = " Tu peux fermer la page : le run continue."
            if arret_demande(resultat.get("id_run")):
                cible = arret_cible(resultat.get("id_run"))
                fin = (f" Arrêt programmé après « {_libelle_barre(cible)} »." if cible
                       else " Arrêt demandé : le run s'arrêtera à la fin de cette étape.")
            if detail.startswith("correction"):
                tentative = detail.split("tentative ")[-1]
                return (f"{libelle} : des erreurs ont ete trouvees, {CORRECTEURS.get(libelle, 'correction en cours')}"
                        f" — tentative {tentative}.{fin}")
            return MESSAGES_ETAPE.get(libelle, libelle) + fin
    return "Le run avance..."


def chrono_du_run(resultat) -> str:
    """Temps total et temps de l'etape en cours (seulement pour le run qui tourne)."""
    run = _run_actif
    if (run is None or run.termine or not resultat or not resultat.get("_en_cours")
            or run.id_run != resultat.get("id_run")):
        return ""
    maintenant = time.time()
    return (f"⏱ {_duree(maintenant - getattr(run, 'debut', maintenant))} · etape en cours depuis "
            f"{_duree(maintenant - getattr(run, 'debut_etape', maintenant))}")


def _resume_etape(libelle, resultat) -> str:
    """L'essentiel d'une etape terminee, en une ligne."""
    try:
        if libelle == "Product Owner":
            stories = resultat["user_stories"].user_stories
            n = {p: sum(1 for us in stories if us.priorite == p) for p in ("haute", "moyenne", "basse")}
            questions = getattr(resultat["user_stories"], "questions", None) or []
            a_repondre = f" · {len(questions[:MAX_QUESTIONS])} question(s) pour toi" if questions and _en_attente(resultat) else ""
            if resultat.get("changements_us"):
                return f"Modification : {modif.resume(resultat['changements_us'])}{a_repondre}"
            return f"{len(stories)} user stories · {n['haute']} haute, {n['moyenne']} moyenne, {n['basse']} basse{a_repondre}"
        if libelle == "Architect":
            archi = resultat["architecture"]
            return " · ".join(s.split(" (")[0] for s in archi.stack_technique[:4]) + f" · {len(archi.structure_modules)} modules"
        if libelle == "Test Agent":
            plan = resultat["plan_tests"]
            revision = " · révisés une fois" if resultat.get("tests_revises") else ""
            return f"{len(plan.cas)} cas de test · {len(plan.fichiers_tests)} fichiers{revision}"
        if libelle == "Developer":
            return f"{len(resultat['sortie_dev'].fichiers_generes)} fichiers générés"
        if libelle == "QA Backend":
            r = resultat["rapport_backend"]
            texte = f"{r.tests_passes}/{r.tests_passes + r.tests_echoues} tests · couverture {r.couverture_pct:.1f} %"
            autres = (getattr(r, "controles", None) or [])[1:]
            return texte + (" · " + _resume_controles(autres) if autres else "")
        if libelle == "Frontend":
            return f"{len(resultat['sortie_frontend'].fichiers_generes)} fichiers générés"
        if libelle == "QA Frontend":
            r = resultat["rapport_frontend"]
            avertissements = getattr(r, "avertissements", None) or []
            controles = getattr(r, "controles", None) or []
            if controles:
                return _resume_controles(controles) + f" · {len(r.fichiers_verifies)} fichiers lus"
            return ("Contrôle statique · " + f"{len(r.fichiers_verifies)} fichiers vérifiés"
                    + (f" · {len(r.erreurs)} erreur(s)" if r.erreurs else "")
                    + (f" · {len(avertissements)} avertissement(s)" if avertissements else ""))
        if libelle == "Dockerization":
            return f"{len(resultat['rapport_dockerisation'].fichiers_generes)} fichiers (Dockerfile, docker-compose…)"
        if libelle == "Validation Docker":
            r = resultat["rapport_validation_docker"]
            if not r.docker_disponible:
                return "non effectuée : Docker non joignable"
            return " · ".join(f"{e.nom} {'OK' if e.succes else 'ÉCHEC'}" for e in r.etapes) or "OK"
        if libelle == "Sécurité":
            r = resultat["rapport_securite"]
            essais = resultat.get("tentative_securite", 1)
            revue = texte_revue(bilan_revue(resultat))
            return (_resume_controles([c for c in r.controles if "(IA)" not in c.nom])
                    + (f" · {revue}" if revue else "")
                    + (f" · corrigé en {essais} essais" if essais > 1 and r.succes else ""))
        if libelle == "Agent E2E":
            plan = resultat["plan_e2e"]
            if not plan.active:
                return "non effectué : désactivé ou Docker non joignable"
            n_api = sum(1 for s in plan.scenarios if s.type == "api")
            return f"{len(plan.scenarios)} scénarios · {n_api} API, {len(plan.scenarios) - n_api} interface"
        if libelle == "Tests E2E":
            r = resultat["rapport_e2e"]
            if not r.docker_disponible:
                return "non effectués : " + " ".join(r.erreurs)
            echecs = ", ".join(e.id for e in r.echecs)
            texte = f"{r.reussis}/{r.total} scénarios réussis" + (f" · en échec : {echecs}" if echecs else "")
            ignores = getattr(r, "ignores", None) or []
            if ignores:
                texte += " · non vérifié(s) : " + ", ".join(e.id for e in ignores)
            if getattr(r, "captures", None):
                texte += f" · {len(r.captures)} capture(s) et vidéo(s)"
            essais = resultat.get("tentative_e2e", 1)
            if essais > 1:
                texte += f" · corrigés en {essais} essais" if r.succes else f" · après {essais} essais"
            historique = getattr(r, "essais", None) or []
            if len(historique) > 1:
                texte += f" · premier essai : {historique[0].reussis}/{historique[0].total}"
            return texte + ("" if r.navigateur else " · API seulement (navigateur absent)")
    except (KeyError, AttributeError, TypeError):
        return ""
    return ""


# ---------- Rendu HTML d'un run ----------

STYLE_CARTE = {
    "ok": ("#FFFFFF", "#10B981", "#111827", "✓ "),
    "en_cours": ("#FFFBF5", "#F97316", "#C2410C", "⏳ "),
    "ko": ("#FFFAFA", "#EF4444", "#B91C1C", "✗ "),
    "attention": ("#FEFCE8", "#EAB308", "#854D0E", "! "),
    "attente": ("#F9FAFB", "#D1D5DB", "#9CA3AF", ""),
}


def _puce(texte, fond, couleur, taille=12):
    return (f'<span style="padding:2px 9px;border-radius:9px;background:{fond};color:{couleur};'
            f'font-weight:700;font-size:{taille}px">{_e(texte)}</span>')


def ancre_etape(libelle) -> str:
    """Id HTML de la carte d'une etape (la barre d'etapes y renvoie)."""
    return "etape-" + re.sub(r"[^a-z0-9]+", "-", _sans_accents(libelle)).strip("-")


def _cartes(resultat, en_cours, partie=None) -> str:
    """Une carte par etape, l'une sous l'autre. Une etape qui a un detail (user
    stories, plan de test, scenarios, erreurs...) s'ouvre d'un clic et le montre
    juste en dessous ; une etape en echec ou a verifier s'ouvre toute seule.
    partie="haut" : seulement la carte Product Owner ; "bas" : toutes les autres
    (dans « Run en cours », les questions du Product Owner s'affichent entre les deux)."""
    blocs = _blocs_par_etape(resultat) if resultat else []
    tokens = tokens_par_carte(resultat)
    cartes = []
    for libelle, etat, detail in etats_des_etapes(resultat):
        fond, bord, couleur, icone = STYLE_CARTE[etat]
        if etat == "ok":
            ligne = _resume_etape(libelle, resultat)
        elif etat == "en_cours":
            ligne = (_resume_etape(libelle, resultat) + " · " if detail.startswith("correction") else "") + (detail or "en cours…")
        elif etat == "ko":
            ligne = f"plantage : {resultat.get('erreur', '')}" if detail == "plantage" else (_resume_etape(libelle, resultat) + f" · {detail}")
        elif etat == "attention" and detail == "arrêt ici":
            ligne = "⏸ le run s'est arrêté ici : cette étape n'a pas démarré"
        elif etat == "attention":
            ligne = _resume_etape(libelle, resultat)
        else:
            ligne = "en attente" if en_cours else "non atteint"
        entete = (f'<div style="flex:1;min-width:0;display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 14px">'
                  f'<span style="font-weight:700;font-size:15px;color:{couleur};min-width:170px">{icone}{_e(libelle)}</span>'
                  f'<span style="font-size:13.5px;color:#374151;overflow-wrap:anywhere">{_e(ligne)}</span>'
                  + (f'<span style="font-size:12px;color:#6B7280;margin-left:auto">'
                     f'{_e(_nombre_tokens(tokens[libelle]["tokens"]))} tokens · {_e(_cout(tokens[libelle]["cout_usd"]))}'
                     f'</span>' if libelle in tokens else "") + '</div>')
        cadre = (f'border:1px solid #E5E7EB;border-left:5px solid {bord};border-radius:10px;background:{fond};'
                 f'scroll-margin-top:12px')
        sections = [b for b in blocs if b[0] == libelle]
        if not sections:
            cartes.append(f'<div id="{ancre_etape(libelle)}" style="{cadre};padding:7px 14px;display:flex">{entete}</div>')
            continue
        contenu = "".join(
            f'<div style="margin-top:12px"><div style="font-weight:700;font-size:14px;color:#111827;margin-bottom:6px">'
            f'{_e(titre)} <span style="color:#6B7280;font-weight:400">({n})</span></div>{corps}</div>'
            for _, titre, n, corps in sections)
        ouverte = " open" if etat in ("ko", "attention") or (
            libelle == "Product Owner" and resultat.get("changements_us") and _en_attente(resultat)) else ""
        cartes.append(
            f'<details id="{ancre_etape(libelle)}" data-cle="etape:{_e(libelle)}"{ouverte} style="{cadre};padding:0">'
            f'<summary style="cursor:pointer;list-style:none;display:flex;align-items:center;gap:12px;'
            f'padding:7px 14px">{entete}<span style="flex:none;font-size:13px;color:#4338CA;font-weight:600">'
            f'Voir le détail ▾</span></summary><div style="padding:0 14px 14px;border-top:1px solid #E5E7EB">'
            f'{contenu}</div></details>')
    cartes = cartes[:1] if partie == "haut" else cartes[1:] if partie == "bas" else cartes
    return '<div style="display:flex;flex-direction:column;gap:6px">' + "".join(cartes) + "</div>"


def _chiffres(resultat) -> str:
    us = resultat.get("user_stories")
    plan = resultat.get("plan_tests")
    qa = resultat.get("rapport_backend")
    terminees = sum(1 for _, etat, _ in etats_des_etapes(resultat) if etat == "ok")
    valeurs = [
        (len(us.user_stories) if us else "—", "user stories"),
        (len(plan.cas) if plan else "—", "cas de test (écrits avant le code)"),
        (f"{qa.tests_passes}/{qa.tests_passes + qa.tests_echoues}" if qa else "—", "tests réussis"),
        (f"{qa.couverture_pct:.0f} %" if qa else "—", "couverture du code"),
        (f"{terminees}/{len(ETAPES_BARRE)}", "étapes terminées"),
        _tuile_tokens(resultat),
        *_tuile_limites(resultat),
    ]
    return ('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0">'
            + "".join(f'<div title="{_e(info[0]) if info else ""}" style="border:1px solid #E5E7EB;border-radius:10px;'
                      f'padding:8px 12px;background:#FFFFFF">'
                      f'<div style="font-size:22px;font-weight:700;color:#111827">{_e(v)}</div>'
                      f'<div style="font-size:12px;color:#6B7280">{_e(t)}</div></div>' for v, t, *info in valeurs)
            + "</div>")


# Noeud du graphe -> carte ou ses tokens sont comptes (une correction compte pour l'agent qui corrige)
NOEUD_VERS_CARTE = {**{noeud: libelle for noeud, libelle, _ in ETAPES_BARRE},
                    "revision_tests": "Test Agent", "correction_backend": "Developer",
                    "correction_frontend": "Frontend", "correction_docker": "Dockerization",
                    "correction_securite": "Sécurité", "correction_e2e": "Agent E2E"}


def _nombre_tokens(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f} M".replace(".", ",")
    if n >= 1_000:
        return f"{n / 1_000:.1f} k".replace(".", ",")
    return str(n)


def _cout(usd: float) -> str:
    return f"≈ {usd:.2f} $".replace(".", ",")


def _detail_tokens(bloc: dict) -> str:
    def n(valeur):
        return f"{valeur:,}".replace(",", " ")
    return (f"entrée {n(bloc['entree'])} · sortie {n(bloc['sortie'])} · cache écrit {n(bloc['cache_ecrit'])} · "
            f"cache lu {n(bloc['cache_lu'])} · coût estimé au tarif de l'API {_cout(bloc['cout_usd'])}")


def _tuile_tokens(resultat) -> tuple:
    conso = consommation_du_run(resultat.get("id_run", ""))
    if not conso:
        return ("—", "tokens consommés")
    total = conso["total"]
    return (_nombre_tokens(total["tokens"]), f"tokens consommés · {_cout(total['cout_usd'])}",
            f"{conso['appels']} appel(s) à Claude : {_detail_tokens(total)}")


def _pourcent(part: float) -> str:
    return f"{part * 100:.0f} %"


def _tuile_limites(resultat) -> list[tuple]:
    """Part des limites du compte Claude prise par le run (abonnement seulement ; aucune case sinon)."""
    limites = (consommation_du_run(resultat.get("id_run", "")) or {}).get("limites") or {}
    if not limites:
        return []
    ordre = [nom for nom in FENETRES if nom in limites] + [nom for nom in limites if nom not in FENETRES]
    principale = limites[ordre[0]]
    autres = " · ".join(f"{_pourcent(limites[nom]['part'])} {FENETRES.get(nom, nom)}" for nom in ordre[1:])
    niveaux = " ; ".join(
        f"{FENETRES.get(nom, nom)} : {_pourcent(limites[nom]['actuel'])} utilisé, remis à zéro le "
        f"{time.strftime('%d/%m à %H:%M', time.localtime(limites[nom]['reset']))}" for nom in ordre)
    return [(f"≈ {_pourcent(principale['part'])}",
             f"de la limite {FENETRES.get(ordre[0], ordre[0])} du compte" + (f" · {autres}" if autres else ""),
             f"Hausse du taux d'utilisation du compte Claude pendant le run (au centième près ; compte aussi ce "
             f"que le compte a consommé ailleurs pendant ce temps). Niveau au dernier appel : {niveaux}")]


def tokens_par_carte(resultat) -> dict[str, dict]:
    """Libelle de carte -> {"tokens", "cout_usd", "detail"} pour les etapes qui ont appele Claude."""
    conso = consommation_du_run((resultat or {}).get("id_run", ""))
    cartes = {}
    for noeud, bloc in (conso.get("par_etape") or {}).items():
        carte = cartes.setdefault(NOEUD_VERS_CARTE.get(noeud, noeud), {"tokens": 0, "cout_usd": 0.0})
        carte["tokens"] += bloc["tokens"]
        carte["cout_usd"] += bloc["cout_usd"]
    return cartes


def chemin_capture(chemin, resultat) -> Path | None:
    """Ou est vraiment une capture du run : les chemins du rapport commencent par
    output/ ; une fois le run archive, ses fichiers sont dans archives/<id du run>/."""
    if not chemin:
        return None
    sortie = Path(resultat.get("dossier_docker", "output")).as_posix().rstrip("/") + "/"
    chemin = Path(chemin).as_posix()
    if chemin.startswith(sortie):
        dossier = _dossier_du_run_ou_archive(resultat)
        if dossier is None:
            return None
        chemin = (dossier / chemin[len(sortie):]).as_posix()
    fichier = Path(chemin)
    return fichier if fichier.is_file() else None


def _nom_etape_capture(chemin) -> str:
    return Path(chemin).stem.split("-", 1)[-1].replace("_", " ")


def galerie_du_run(resultat):
    """Galerie « Captures et videos E2E » du run choisi : un clic agrandit une image,
    les fleches passent a la suivante, les videos se lisent sur place. Seuls ces
    fichiers sont envoyes au navigateur, jamais le reste du dossier (.env...)."""
    captures = getattr((resultat or {}).get("rapport_e2e"), "captures", None) or []
    elements = []
    if resultat and not resultat.get("_en_cours"):
        for capture in captures:
            for etape in getattr(capture, "etapes", []) or []:
                fichier = chemin_capture(etape, resultat)
                if fichier:
                    elements.append((str(fichier), f"{capture.id} · {_nom_etape_capture(etape)}"))
            for chemin, legende in ((capture.image, "capture de fin"), (capture.video, "vidéo")):
                fichier = chemin_capture(chemin, resultat)
                if fichier:
                    elements.append((str(fichier), f"{capture.id} · {legende}"))
    return gr.update(value=elements or None, visible=bool(elements))


def _bloc_captures(resultat):
    """Sous « Tests E2E » : la liste des scenarios d'interface et de leurs etapes
    capturees. Les images et les videos elles-memes sont dans la galerie (onglet
    « Runs existants »), pour ne pas les montrer deux fois."""
    captures = getattr(resultat.get("rapport_e2e"), "captures", None) or []
    if not captures:
        return None
    style_td = 'style="padding:6px;border-bottom:1px solid #F1F5F9;vertical-align:top"'
    lignes = ""
    for capture in captures:
        etapes = [_nom_etape_capture(c) for c in getattr(capture, "etapes", []) or []]
        preuves = " · ".join(t for t, f in (("capture de fin", capture.image), ("vidéo", capture.video)) if f)
        lignes += (f"<tr><td {style_td}><b>{_e(capture.id)}</b></td><td {style_td}>{_e(', '.join(etapes)) or '—'}</td>"
                   f"<td {style_td}>{_e(preuves) or '—'}</td></tr>")
    entete = ('<div style="font-size:13px;margin-bottom:8px">Pour voir les images en grand et lire les vidéos : '
              "<b>la galerie sous le run, dans l'onglet « Runs existants »</b>. Les fichiers sont dans e2e/captures "
              "et e2e/etapes de l'application (fermer l'explorateur avant un nouveau run).</div>")
    return ("Captures et videos des scenarios d'interface", len(captures),
            entete + '<table style="width:100%;border-collapse:collapse;font-size:13px;color:#111827">'
            '<tr><th style="text-align:left;padding:6px;color:#6B7280">Scénario</th>'
            '<th style="text-align:left;padding:6px;color:#6B7280">Étapes capturées</th>'
            '<th style="text-align:left;padding:6px;color:#6B7280">Preuves</th></tr>' + lignes + "</table>")


# Titre des erreurs, par etape (sous la carte de l'etape) et toutes ensemble (_details)
TITRE_ERREURS_ETAPE = "Erreurs trouvees par le controle"
TITRE_ERREURS = "Erreurs trouvees par les controles"


BADGES_CHANGEMENT = {"ajoutee": ("+ AJOUTÉE", "#DCFCE7", "#166534", "#86EFAC"),
                     "modifiee": ("~ MODIFIÉE", "#FEF3C7", "#92400E", "#FCD34D"),
                     "supprimee": ("− SUPPRIMÉE", "#FEE2E2", "#991B1B", "#FCA5A5")}


def _html_changements(changements, demande="") -> str:
    """« Demander une modification » : relecture compacte. Une ligne par user story touchee
    (on clique pour l'ouvrir) ; pour une user story modifiee, seulement les lignes ajoutees
    (en vert) et retirees (en rouge barre). Puis ce qui sera refait apres l'approbation."""
    plus = "color:#166534;background:#F0FDF4;padding:2px 6px;border-radius:4px"
    moins = "color:#991B1B;background:#FEF2F2;padding:2px 6px;border-radius:4px;text-decoration:line-through"
    neutre = "color:#4B5563;padding:2px 6px"
    morceaux = [f'<p style="margin:0 0 8px;font-size:13px;color:#4B5563">Ta demande : « {_e(demande)} »</p>'] if demande else []
    premiere = True
    for c in changements:
        if c["statut"] not in BADGES_CHANGEMENT:
            continue
        badge, fond, texte, bord = BADGES_CHANGEMENT[c["statut"]]
        if c["statut"] == "modifiee":
            retirees, ajoutees = modif.ecarts(c)
            restantes = sum(1 for l in c["apres"].splitlines() if l.strip().startswith("- ")) - sum(
                1 for l in ajoutees if l.startswith("- "))
            sans_tiret = lambda l: l[2:] if l.startswith("- ") else l  # noqa: E731
            lignes = ([f'<div style="{moins}">− {_e(sans_tiret(l))}</div>' for l in retirees]
                      + [f'<div style="{plus}">+ {_e(sans_tiret(l))}</div>' for l in ajoutees]
                      + [f'<div style="{neutre}">Le reste de la user story est inchangé ({restantes} critère(s)).</div>'])
        else:
            style = plus if c["statut"] == "ajoutee" else moins
            signe = "+" if c["statut"] == "ajoutee" else "−"
            source = [l.strip() for l in (c["apres"] or c["avant"]).splitlines() if l.strip()]
            lignes = ([f'<div style="{neutre}">{_e(source[0])}</div>'] if source else []) + [
                f'<div style="{style}">{signe} {_e(l[2:] if l.startswith("- ") else l)}</div>' for l in source[1:]]
        ouverte = " open" if premiere else ""
        premiere = False
        morceaux.append(
            f'<details{ouverte} style="border:1px solid {bord};border-radius:10px;margin-bottom:6px;background:#FFFFFF">'
            f'<summary style="cursor:pointer;list-style:none;display:flex;gap:10px;align-items:center;padding:8px 12px">'
            f'<span style="font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;white-space:nowrap;'
            f'background:{fond};color:{texte}">{badge}</span><b>{_e(c["id"])}</b>'
            f'<span style="flex:1">{_e(c["titre"])}</span><span style="font-size:12.5px;color:#4B5563">'
            f'{_e(modif.en_bref(c))}</span><span style="font-size:12.5px;color:#4338CA;font-weight:600">Voir ▾</span>'
            f'</summary><div style="padding:0 12px 10px;font-size:13px;display:flex;flex-direction:column;gap:3px">'
            f'{"".join(lignes)}</div></details>')
    etapes = "".join(
        f'<div style="display:grid;grid-template-columns:170px 1fr;gap:8px;padding:5px 10px;border-radius:8px;'
        f'margin-bottom:4px;{"background:#FFF7ED;border:1px solid #FDBA74" if ia else "background:#F6F6F3;border:1px solid #E5E5DF"}">'
        f'<b>{_e(etape)}</b><span>{_e(texte)}</span></div>' for etape, texte, ia in modif.ETAPES_REFAITES[1:])
    touches = ", ".join(modif.ids_touches(changements))
    morceaux.append(f'<details style="font-size:13px;margin-top:4px"><summary style="cursor:pointer;color:#4B5563">'
                    f'Après ton approbation : Architect, Test Agent{f" (tests de {touches})" if touches else ""}, '
                    f'Developer… <span style="color:#4338CA;font-weight:600">ce qui sera refait ▾</span></summary>'
                    f'<div style="margin-top:6px">{etapes}</div></details>')
    return "".join(morceaux)


def _blocs_par_etape(resultat) -> list[tuple[str, str, int, str]]:
    """Le detail de chaque etape : (etape, titre, nombre, contenu HTML). Il s'affiche
    sous la carte de son etape (user stories sous Product Owner, plan de test sous
    Test Agent...) au lieu d'etre regroupe en bas de la page."""
    blocs = []
    style_table = 'style="width:100%;border-collapse:collapse;font-size:13px;color:#111827"'
    style_th = 'style="text-align:left;padding:6px;border-bottom:1px solid #E5E7EB;color:#6B7280"'
    style_td = 'style="padding:6px;border-bottom:1px solid #F1F5F9"'
    changements = resultat.get("changements_us")
    if changements:
        blocs.append(("Product Owner", "Changements proposés", len(modif.ids_touches(changements)),
                      _html_changements(changements, getattr(resultat.get("besoin"), "demande_modification", ""))))
    us = resultat.get("user_stories")
    if us:
        lignes = "".join(
            f"<tr><td {style_td}>{_e(s.id)}</td><td {style_td}>{_e(s.titre)}</td>"
            f"<td {style_td}>{_puce(s.priorite, *COULEURS_PRIORITE.get(s.priorite, ('#F1F5F9', '#475569')))}</td>"
            f"<td {style_td}>{len(s.criteres_acceptation)}</td></tr>" for s in us.user_stories)
        tableau = (f"<table {style_table}><tr><th {style_th}>ID</th><th {style_th}>User story</th>"
                   f"<th {style_th}>Priorite</th><th {style_th}>Criteres</th></tr>{lignes}</table>")
        if changements:  # modification : la liste complete reste disponible, repliee
            tableau = (f'<details style="font-size:13px"><summary style="cursor:pointer;color:#4338CA;font-weight:600">'
                       f'Voir toutes les user stories ▾</summary>{tableau}</details>')
        blocs.append(("Product Owner", "User stories", len(us.user_stories), tableau))
    plan = resultat.get("plan_tests")
    if plan:
        lignes = "".join(
            f"<tr><td {style_td}>{_e(c.id)}</td><td {style_td}>{_e(c.user_story)}</td>"
            f"<td {style_td}><code>{_e(c.methode)} {_e(c.route)}</code></td><td {style_td}>{_e(c.code_attendu)}</td>"
            f"<td {style_td}>{_e(c.scenario)}</td></tr>" for c in plan.cas)
        blocs.append(("Test Agent", "Plan de test du Test Agent", len(plan.cas),
                      f"<table {style_table}><tr><th {style_th}>Cas</th><th {style_th}>US</th><th {style_th}>Requete</th>"
                      f"<th {style_th}>Code attendu</th><th {style_th}>Scenario</th></tr>{lignes}</table>"))
    archi = resultat.get("architecture")
    if archi:
        modules = "".join(f"<li>{_e(m)}</li>" for m in archi.structure_modules)
        blocs.append(("Architect", "Architecture", len(archi.structure_modules),
                      f'<div style="font-size:13px;color:#111827"><b>Stack :</b> {_e(", ".join(archi.stack_technique))}'
                      f'<ul style="margin:6px 0 0 18px">{modules}</ul></div>'))
    plan_e2e = resultat.get("plan_e2e")
    if plan_e2e and plan_e2e.scenarios:
        rapport_e2e = resultat.get("rapport_e2e")
        joues = bool(rapport_e2e and rapport_e2e.docker_disponible and rapport_e2e.total)
        en_echec = {e.id for e in rapport_e2e.echecs} if joues else set()
        ignores = {e.id for e in getattr(rapport_e2e, "ignores", None) or []} if joues else set()
        lignes = "".join(
            f"<tr><td {style_td}>{_e(s.id)}</td><td {style_td}>{_e(s.type)}</td><td {style_td}>{_e(s.user_story)}</td>"
            f"<td {style_td}>{_e(s.description)}</td><td {style_td}>"
            f"{('✗ echec' if s.id in en_echec else '○ non verifie' if s.id in ignores else '✓ OK') if joues else '—'}"
            f"</td></tr>" for s in plan_e2e.scenarios)
        blocs.append(("Agent E2E", "Scenarios E2E (Agent E2E)", len(plan_e2e.scenarios),
                      f"<table {style_table}><tr><th {style_th}>ID</th><th {style_th}>Type</th><th {style_th}>US</th>"
                      f"<th {style_th}>Scenario</th><th {style_th}>Resultat</th></tr>{lignes}</table>"))
    historique = getattr(resultat.get("rapport_e2e"), "essais", None) or []
    if len(historique) > 1 or any(essai.echecs for essai in historique):
        lignes = ""
        for essai in historique:
            if not essai.echecs:
                lignes += (f"<tr><td {style_td}>{essai.numero}</td><td {style_td}>{essai.reussis}/{essai.total}</td>"
                           f"<td {style_td}>—</td><td {style_td}>—</td><td {style_td}>✓ tout passe</td></tr>")
            for echec in essai.echecs:
                lignes += (f"<tr><td {style_td}>{essai.numero}</td><td {style_td}>{essai.reussis}/{essai.total}</td>"
                           f"<td {style_td}>{_e(echec.id)} ({_e(echec.type)})</td><td {style_td}>{_e(echec.cause)}</td>"
                           f"<td {style_td}><code style=\"white-space:pre-wrap\">{_e(echec.message)}</code></td></tr>")
        blocs.append(("Tests E2E", "Essais des Tests E2E (erreurs et corrections)", len(historique),
                      f"<table {style_table}><tr><th {style_th}>Essai</th><th {style_th}>Reussis</th>"
                      f"<th {style_th}>Scenario</th><th {style_th}>Corrige par</th><th {style_th}>Erreur</th>"
                      f"</tr>{lignes}</table>"))
    def _fichiers(etape, titre, fichiers):
        if fichiers:
            items = "".join(f"<li><code>{_e(f)}</code></li>" for f in fichiers[:200])
            blocs.append((etape, titre, len(fichiers),
                          f'<ul style="margin:0 0 0 18px;font-size:13px;columns:2 260px">{items}</ul>'))
    _fichiers("Developer", "Fichiers générés", getattr(resultat.get("sortie_dev"), "fichiers_generes", None))
    qa = resultat.get("rapport_backend")
    if qa is not None and getattr(qa, "controles", None):
        blocs.append(("QA Backend", "Contrôles", len(qa.controles),
                      _tableau_controles(qa.controles, style_table, style_th, style_td)))
    elif qa is not None:  # run d'avant le tableau des controles
        blocs.append(("QA Backend", "Résultat de pytest", qa.tests_passes + qa.tests_echoues,
                      f'<div style="font-size:13.5px">{qa.tests_passes} réussi(s), {qa.tests_echoues} en échec, '
                      f'couverture du code {qa.couverture_pct:.1f} %.</div>'))
    _fichiers("Frontend", "Fichiers générés", getattr(resultat.get("sortie_frontend"), "fichiers_generes", None))
    controles_front = getattr(resultat.get("rapport_frontend"), "controles", None) or []
    if controles_front:
        blocs.append(("QA Frontend", "Contrôles", len(controles_front),
                      _tableau_controles(controles_front, style_table, style_th, style_td)))
        fichiers_lus = getattr(resultat.get("rapport_frontend"), "fichiers_verifies", None) or []
        if fichiers_lus:
            items = "".join(f"<li><code>{_e(f)}</code></li>" for f in fichiers_lus[:200])
            blocs.append(("QA Frontend", "Fichiers lus", len(fichiers_lus),
                          f'<details style="font-size:13px"><summary style="cursor:pointer;color:#4338CA;'
                          f'font-weight:600">Afficher ▾</summary><ul style="margin:6px 0 0 18px;columns:2 260px">'
                          f"{items}</ul></details>"))
    else:  # run d'avant le tableau des controles
        _fichiers("QA Frontend", "Fichiers vérifiés", getattr(resultat.get("rapport_frontend"), "fichiers_verifies", None))
    avertissements_front = getattr(resultat.get("rapport_frontend"), "avertissements", None) or []
    if avertissements_front and not controles_front:
        items = "".join(f"<li>{_e(a)}</li>" for a in avertissements_front[:10])
        blocs.append(("QA Frontend", "Avertissements (ne bloquent pas le run)", len(avertissements_front),
                      '<div style="font-size:13px;color:#78350F;margin-bottom:4px">Signalés seulement : ils '
                      "annoncent souvent un échec aux Tests E2E (ex : route d'API appelée mais absente du "
                      f'backend).</div><ul style="margin:0 0 0 18px;font-size:13px;color:#78350F">{items}</ul>'))
    _fichiers("Dockerization", "Fichiers Docker", getattr(resultat.get("rapport_dockerisation"), "fichiers_generes", None))
    validation = resultat.get("rapport_validation_docker")
    if validation is not None and validation.etapes:
        lignes = "".join(
            f"<tr><td {style_td}>{_e(e.nom)}</td><td {style_td}>{'✓ OK' if e.succes else '✗ ÉCHEC'}</td>"
            f"<td {style_td}>{_e(e.details)}</td></tr>" for e in validation.etapes)
        blocs.append(("Validation Docker", "Contrôles", len(validation.etapes),
                      f"<table {style_table}><tr><th {style_th}>Contrôle</th><th {style_th}>Résultat</th>"
                      f"<th {style_th}>Détail</th></tr>{lignes}</table>"))
    securite = resultat.get("rapport_securite")
    if securite is not None and securite.controles:
        bilan = bilan_revue(resultat)
        revue = texte_revue(bilan)
        # La ligne de la revue dit ou en sont les remarques ; toutes decidees : plus d'avertissement
        controles_secu = [c.model_copy(update={
            "detail": re.sub(r"\d+ remarque\(s\) à décider.*$", revue.removeprefix("revue de Claude : "), c.detail),
            "resultat": "ok" if not bilan["a_decider"] else c.resultat}) if "(IA)" in c.nom and revue else c
            for c in securite.controles]
        blocs.append(("Sécurité", "Contrôles", len(controles_secu),
                      _tableau_controles(controles_secu, style_table, style_th, style_td)))
        corrigees = getattr(securite, "corrigees_auto", None) or []
        if corrigees:
            blocs.append(("Sécurité", "Corrigées automatiquement — confiance forte et contraire à une user story approuvée",
                          len(corrigees), _cartes_remarques(corrigees)))
        if getattr(securite, "remarques", None):
            remarques = decisions_securite.avec_decisions(resultat.get("id_run", ""), securite.remarques)
            a_decider = sum(1 for r in remarques if not r.decision and not r.auto)
            titre = ("Remarques de Claude — l'IA peut se tromper : rien n'est corrigé sans ton accord"
                     + (f" · {a_decider} à décider" if a_decider else " · toutes décidées"))
            if any(r.decision == "envoyee" and not r.note_decision.startswith("choisie par toi") for r in remarques):
                # envoi par bouton apres la fin du run : les Tests E2E de ce run ne l'ont pas vu
                titre += " · après un envoi, relance les Tests E2E"
            choix = (decisions_securite.lire_choix(resultat.get("id_run", ""))
                     if statut_du_run(resultat) == "A DECIDER" else None)
            if choix is not None:
                titre += f" · {len(choix)} choix fait(s) : valide en haut de « Run en cours »"
            blocs.append(("Sécurité", titre, len(remarques),
                          _cartes_remarques(remarques, resultat.get("id_run", ""), choix)))
    bloc_captures = _bloc_captures(resultat)
    if bloc_captures:
        blocs.append(("Tests E2E", *bloc_captures))
    controles = [("QA Backend", resultat.get("rapport_backend")), ("QA Frontend", resultat.get("rapport_frontend")),
                 ("Validation Docker", resultat.get("rapport_validation_docker")),
                 ("Sécurité", resultat.get("rapport_securite"))]
    rapport_e2e = resultat.get("rapport_e2e")
    if rapport_e2e is not None and rapport_e2e.docker_disponible:
        controles.append(("Tests E2E", rapport_e2e))
    for etape, rapport in controles:
        if rapport is not None and not rapport.succes and rapport.erreurs:
            erreurs = [str(err) for err in rapport.erreurs]
            blocs.append((etape, TITRE_ERREURS_ETAPE, len(erreurs), _liste_erreurs(erreurs)))
    return blocs


def _liste_erreurs(erreurs) -> str:
    items = "".join(f'<li style="margin-bottom:4px"><pre style="white-space:pre-wrap;margin:0;font-size:12px">{_e(err[:1500])}</pre></li>'
                    for err in erreurs[:10])
    return f'<ul style="margin:0 0 0 18px;color:#991B1B">{items}</ul>'


def _section(titre, n, contenu) -> str:
    return (f'<details style="margin-top:8px;border:1px solid #E5E7EB;border-radius:10px;padding:8px 12px;background:#FFFFFF">'
            f'<summary style="cursor:pointer;font-weight:700;font-size:14px;color:#111827">{_e(titre)} '
            f'<span style="color:#6B7280;font-weight:400">({n})</span></summary>'
            f'<div style="margin-top:8px">{contenu}</div></details>')


def _details(resultat) -> str:
    """Tout le detail d'un run, replie, section par section (les erreurs de tous les
    controles ensemble). La vue du run, elle, range chaque section sous son etape."""
    blocs = _blocs_par_etape(resultat)
    sections = [_section(titre, n, contenu) for _, titre, n, contenu in blocs if titre != TITRE_ERREURS_ETAPE]
    erreurs = []
    for _, titre, _, contenu in blocs:
        if titre == TITRE_ERREURS_ETAPE:
            erreurs.append(contenu)
    if erreurs:
        nombre = sum(n for _, titre, n, _ in blocs if titre == TITRE_ERREURS_ETAPE)
        sections.append(_section(TITRE_ERREURS, nombre, "".join(erreurs)))
    return "".join(sections)


FLECHE = '<span style="color:#9CA3AF;margin:0 3px">→</span>'
_BARRE_PAUSE = '<span style="display:inline-block;width:3px;height:9px;margin:0 1.5px;background:#FFFFFF"></span>'
ROND_ARRET = ('<span title="Le run s\'arrêtera ici" style="display:inline-flex;align-items:center;justify-content:center;'
              'width:22px;height:22px;margin:0 4px;border-radius:50%;background:#B91C1C;vertical-align:middle">'
              + _BARRE_PAUSE * 2 + '</span>')


def _apres_quelle_etape(resultat):
    """Noeud apres lequel le run qui tourne s'arretera (None si aucun arret demande)."""
    id_run = (resultat or {}).get("id_run")
    if not (resultat or {}).get("_en_cours") or not _est_le_run_qui_tourne(id_run) or not arret_demande(id_run):
        return None
    cible = arret_cible(id_run)
    if cible:
        return cible
    etats = etats_des_etapes(resultat)
    return next((noeud for (noeud, _, _), (_, etat, _) in zip(ETAPES_BARRE, etats) if etat == "en_cours"), None)


def _puces_etapes(resultat) -> str:
    """La barre d'etapes. Pendant le run qui tourne, l'etape en cours et les suivantes
    (sauf la derniere) se cliquent : point d'arret juste apres (rond rouge ⏸)."""
    id_run = (resultat or {}).get("id_run")
    cliquable = bool((resultat or {}).get("_en_cours")) and _est_le_run_qui_tourne(id_run)
    arret_apres = _apres_quelle_etape(resultat)
    morceaux = []
    etats = etats_des_etapes(resultat)
    for i, ((noeud, _, _), (libelle, etat, detail)) in enumerate(zip(ETAPES_BARRE, etats)):
        fond, bord, texte, icone = STYLES_ETAT[etat]
        suffixe = f" · {detail}" if detail else ""
        point = cliquable and etat in ("en_cours", "attente") and i < len(ETAPES_BARRE) - 1
        attributs = (f' data-point-arret="{noeud}" title="Clique pour arrêter le run juste après cette étape"'
                     if point else "")
        morceaux.append(
            f'<a href="#{ancre_etape(libelle)}"{attributs} style="display:inline-block;margin:3px 0;padding:5px 9px;'
            f'border-radius:8px;border:1.5px solid {bord};background:{fond};color:{texte};font-weight:600;'
            f'font-size:12.5px;text-decoration:none;cursor:{"pointer" if point else "default"}">'
            f'{icone}{_e(libelle)}{_e(suffixe)}</a>')
        if i < len(ETAPES_BARRE) - 1:
            morceaux.append(ROND_ARRET if noeud == arret_apres else FLECHE)
    return "".join(morceaux)


def vue_run(resultat, avec_chrono=False, partie=None) -> str:
    """Tout un run en HTML : statut, barre d'etapes, « en ce moment », chiffres, cartes, detail.
    partie="haut" : jusqu'a la carte Product Owner comprise ; "bas" : les cartes suivantes
    et les liens (« Run en cours » place les questions du Product Owner entre les deux)."""
    if partie == "bas":
        if not resultat:
            return ""
        return (f"{_cartes(resultat, statut_du_run(resultat) == 'EN COURS', 'bas')}"
                f'<div style="margin-top:10px">{liens_application(resultat)}</div>')
    if not resultat:
        return ('<div style="border:1px dashed #D1D5DB;border-radius:12px;padding:28px;text-align:center;'
                'color:#6B7280;font-size:15px">Aucun run en cours. Lance un projet dans « Nouveau projet », '
                "ou choisis un run dans « Runs existants ».</div>")
    statut = statut_du_run(resultat)
    fond, couleur = COULEURS_STATUT.get(statut, ("#F3F4F6", "#374151"))
    besoin = resultat.get("besoin")
    titre = titre_affiche(besoin) if besoin else ""
    chrono = chrono_du_run(resultat) if avec_chrono else ""
    en_cours = statut == "EN COURS"
    fond_message = {"EN COURS": "#FFEDD5", "SUCCES": "#DCFCE7", "VALIDATION INCOMPLETE": "#FEF3C7",
                    "A APPROUVER": "#FFEDD5", "A DECIDER": "#FFEDD5", "INTERROMPU": "#FFEDD5",
                    "BLOCAGE MACHINE": "#EDE9FE",
                    "ECHECS E2E": "#FEF3C7"}.get(statut, "#FEE2E2")
    couleur_message = {"EN COURS": "#7C2D12", "SUCCES": "#14532D", "VALIDATION INCOMPLETE": "#78350F",
                       "A APPROUVER": "#7C2D12", "A DECIDER": "#7C2D12", "INTERROMPU": "#7C2D12",
                       "BLOCAGE MACHINE": "#4C1D95",
                       "ECHECS E2E": "#78350F"}.get(statut, "#7F1D1D")
    titre_message = {"EN COURS": "En ce moment", "SUCCES": "Resultat"}.get(statut, "A faire")
    return (
        f'<div style="border:1px solid {"#FDBA74" if en_cours else "#E5E7EB"};border-radius:12px;padding:14px 16px;'
        f'background:{"#FFFBF5" if en_cours else "#FFFFFF"}">'
        f'<div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px">'
        f'<div>{_puce(statut, fond, couleur, 13)} <b style="font-size:18px;margin-left:8px;color:#111827">{_e(titre)}</b>'
        f' <span style="color:#6B7280;font-size:13px">· {_e(resultat.get("id_run", ""))}</span></div>'
        f'<div style="font-size:13px;color:#C2410C;font-weight:600">{_e(chrono)}</div></div>'
        f'<div style="margin-top:10px">{_puces_etapes(resultat)}</div>'
        f'<div style="margin-top:10px;font-size:13.5px;color:{couleur_message};background:{fond_message};'
        f'border-radius:8px;padding:8px 12px"><b>{titre_message} :</b> {_e(message_en_ce_moment(resultat))}</div>'
        f"</div>{_chiffres(resultat)}"
        '<div style="font-size:13px;color:#4B5563;margin:4px 0 8px">Clique sur une étape pour voir son détail '
        'juste en dessous (user stories, plan de test, fichiers, scénarios, erreurs…).</div>'
        f"{_cartes(resultat, en_cours, partie)}"
        + ("" if partie == "haut" else f'<div style="margin-top:10px">{liens_application(resultat)}</div>'))


def alerte_depuis_texte(texte) -> str:
    """Messages courts (entree refusee, rejeu impossible...) en encadre visible."""
    texte = (texte or "").strip()
    if not texte.startswith(("⚠️", "❌ Entree", "❌ Le run s'est arrete")):
        return ""
    return (f'<div style="border:1px solid #FCD34D;background:#FFFBEB;color:#78350F;border-radius:10px;'
            f'padding:10px 14px;font-size:14px;margin-bottom:8px">{_e(texte)}</div>')


# ---------- Evenements ----------

# Un seul bouton « Relancer » : le premier choix de la liste reprend le run la
# ou il s'est arrete (ancien « Reprendre »), les autres le rejouent a partir
# de l'etape choisie (ancien « Rejouer »).
REPRISE = "La ou il s'est arrete"


def _est_le_run_qui_tourne(id_run) -> bool:
    return run_en_cours() and bool(id_run) and _run_actif.id_run == id_run


def choix_de_relance(id_run) -> list[str]:
    """Choix de la liste « Relancer a partir de » pour ce run : d'abord la ou
    il s'est arrete (s'il a plante ou ete interrompu), puis chaque etape."""
    etapes = list(ETAPES_REJOUABLES)
    if not id_run or _est_le_run_qui_tourne(id_run):
        return etapes  # un run qui tourne ne s'est pas arrete
    # Seulement les etapes que ce run a vraiment faites
    atteintes = etapes_atteintes(id_run)
    if atteintes:
        etapes = [libelle for libelle, noeud in ETAPES_REJOUABLES.items() if noeud in atteintes] or etapes
    try:
        suivante = point_de_reprise(id_run).next
    except RepriseImpossible:
        return etapes  # termine sans plantage : rien a reprendre
    if not suivante:
        return etapes
    return [f"{REPRISE} ({_libelle_etape(suivante[0])})"] + etapes


def _etape_du_choix(choix) -> str:
    """« La ou il s'est arrete (Developer) » -> « Developer »."""
    if choix and choix.startswith(REPRISE):
        return choix[len(REPRISE):].strip(" ()")
    return choix or ""


def libelle_relancer(choix):
    etape = _etape_du_choix(choix)
    return gr.update(value=f"Relancer à partir de « {etape} »" if etape else "Relancer")


# Echec d'un controle apres toutes les corrections : on repart de l'agent qui
# produit ce que le controle juge (apres avoir modifie ses regles)
ETAPE_A_REFAIRE_APRES_ECHEC = {"backend": "Developer", "frontend": "Frontend", "docker": "Dockerization",
                               "securite": "Sécurité", "e2e": "Tests E2E"}


def run_archive(resultat) -> bool:
    """Les fichiers du run ont ete deplaces dans archives/ par un run plus recent :
    le relancer ecrirait dans le output/ d'un autre projet."""
    return bool(resultat and resultat.get("id_run")) and _fichiers_du_run(resultat) is None


def _etape_proposee(choix, resultat) -> str:
    """Choix propose par defaut : la ou il s'est arrete s'il a plante ; sinon
    l'etape a refaire, pas le Product Owner (qui refait tout le run)."""
    if choix[0].startswith(REPRISE) or not resultat:
        return choix[0]
    statut = statut_du_run(resultat)
    if statut == "VALIDATION INCOMPLETE":
        # Chromium absent : rejouer les Tests E2E ; Docker absent : repartir de la Validation Docker
        etape = "Tests E2E" if etapes_non_effectuees(resultat) == ["interface"] else "Validation Docker"
        if etape in choix:
            return etape
    if statut in ("ECHEC", "BLOCAGE MACHINE"):
        etape = ETAPE_A_REFAIRE_APRES_ECHEC.get(str(resultat.get("etape", "")).split(" ")[0])
        if etape in choix:
            return etape
    if statut == "ECHECS E2E" and "Tests E2E" in choix:
        return "Tests E2E"  # scenarios encore KO : on les rejoue (ex : apres avoir ajoute une cle)
    return choix[0]


def relance_pour(id_run, resultat):
    """Liste et bouton « Relancer » pour le run choisi (bouton grise pendant
    un run, caches si le run est archive). Sorties : liste, bouton."""
    choix = choix_de_relance(id_run)
    premier = _etape_proposee(choix, resultat)
    if premier not in choix:
        # sinon Gradio refuse : « Sécurité is not in the list of choices: ['Agent E2E'] »
        premier = choix[0] if choix else None
    etape = _etape_du_choix(premier)
    occupe = run_en_cours() or bool(resultat and resultat.get("_en_cours"))
    visible = not run_archive(resultat) and statut_du_run(resultat) not in ("A APPROUVER", "A DECIDER")
    return (gr.update(choices=choix, value=premier, visible=visible),
            gr.update(value=f"Relancer à partir de « {etape} »", interactive=not occupe, visible=visible))


def _encadre(titre, texte, fond, bord, couleur, commande="") -> str:
    bloc_commande = (f'<code style="display:block;margin-top:8px;padding:8px 10px;background:#FFFFFF;'
                     f'border-radius:6px;font-size:13px;overflow-wrap:anywhere">{_e(commande)}</code>'
                     if commande else "")
    return (f'<div style="border:1px solid {bord};background:{fond};color:{couleur};border-radius:10px;'
            f'padding:12px 14px;font-size:15px;line-height:1.5"><strong>{_e(titre)}</strong> {_e(texte)}'
            f'{bloc_commande}</div>')


def panneau_du_run(id_run, resultat) -> str:
    """Ce qu'on peut faire avec le run choisi, en clair : dernier run, run archive,
    echec, plantage... (affiche au-dessus de « Relancer »)."""
    if not id_run or not resultat:
        return ""
    statut = statut_du_run(resultat)
    if statut == "EN COURS":
        return _encadre("Run en cours.", "Suivez-le dans l'onglet « Run en cours ».",
                        "#FFF7ED", "#FDBA74", "#7C2D12")
    if statut == "A DECIDER" and not run_archive(resultat):
        return _encadre("Remarques de sécurité à décider.",
                        "Le run s'est arrêté après la Sécurité. Clique sur « Décider et continuer dans Run en "
                        "cours » : choisis pour chaque remarque (carte Sécurité), puis « Valider mes choix et "
                        "continuer ».", "#FFF7ED", "#FDBA74", "#7C2D12")
    if statut == "A APPROUVER" and not run_archive(resultat):
        return _encadre("En attente de ton approbation.",
                        "Clique sur « Relire dans Run en cours » : le Product Owner t'y pose ses "
                        "questions, et tu approuves en un clic.", "#FFF7ED", "#FDBA74", "#7C2D12")
    if run_archive(resultat):
        commande = f"cd archives/{id_run} ; docker compose -p {id_run} up -d"
        titres_fin = {"SUCCES": "Run réussi, archivé.",
                      "VALIDATION INCOMPLETE": "Run terminé sans validation complète, archivé.",
                      "ECHECS E2E": "Run terminé avec des échecs E2E, archivé."}
        if statut in titres_fin:
            return _encadre(titres_fin[statut],
                            "Un run plus récent a remplacé output/. Ses fichiers restent téléchargeables, "
                            "mais il ne peut plus être relancé ici. Pour revoir son application :",
                            "#F3F4F6", "#D1D5DB", "#1F2937", commande)
        return _encadre(f"{statut.capitalize()} à « {ETAPES_ECHEC_LISIBLES.get(resultat.get('etape'), LIBELLES_NOEUDS.get(resultat.get('etape'), resultat.get('etape')))} », archivé.",
                        "Un run plus récent a remplacé output/ : ce run ne peut plus être repris. "
                        "Corrigez la cause (règle de l'agent, clé, machine), puis « Relancer comme "
                        "nouveau projet ».", "#FEF2F2", "#FCA5A5", "#7F1D1D")
    if statut in ("SUCCES", "ECHECS E2E"):
        echecs = getattr(resultat.get("rapport_e2e"), "echecs", None) or []
        if echecs:
            rapport = resultat["rapport_e2e"]
            return _encadre("Dernier run, ses fichiers sont dans output/.",
                            f"Tests E2E : {rapport.reussis}/{rapport.total}, en échec : "
                            f"{', '.join(e.id for e in echecs)}. Corrigez la cause, puis relancez à partir "
                            "de « Tests E2E » : le code n'est pas refait.", "#FFFBEB", "#FCD34D", "#78350F")
        return _encadre("Dernier run, ses fichiers sont dans output/.",
                        "Tout est réussi. Relancez seulement après avoir modifié un agent.",
                        "#ECFDF5", "#6EE7B7", "#065F46")
    return _encadre("Dernier run.", message_en_ce_moment(resultat), "#FFFBEB", "#FCD34D", "#78350F")


def bouton_nouveau_projet_pour(resultat):
    """« Relancer comme nouveau projet » : pour un run archive qui n'a pas reussi."""
    return gr.update(visible=run_archive(resultat) and statut_du_run(resultat) not in ("SUCCES", "VALIDATION INCOMPLETE")
                     and bool(resultat.get("besoin")))


def preremplir_depuis_run(id_run):
    """Clic sur « Relancer comme nouveau projet » : le formulaire reprend la demande
    du run choisi, et l'onglet « Nouveau projet » s'ouvre.
    Sorties : titre, description, utilisateurs, fonctionnalites, organisation, onglets."""
    besoin = etat_du_run((id_run or "").strip()).get("besoin")
    if besoin is None:
        return (gr.update(),) * 5 + (gr.update(),)
    donnees = besoin.model_dump() if hasattr(besoin, "model_dump") else dict(besoin)
    return (donnees.get("titre_projet", ""), donnees.get("description", ""),
            donnees.get("utilisateurs_cibles", ""), ", ".join(donnees.get("fonctionnalites_cles") or []),
            donnees.get("structure_projet", ""), gr.Tabs(selected="nouveau"))


# Etape d'ou repart chaque relance (pour l'affichage du debut de la relance)
_DEPART_DU_RUN: dict[str, str] = {}


def relancer_pipeline(id_run, choix, sections_choisies):
    """Clic sur « Relancer » : reprise si le premier choix (la ou il s'est
    arrete) est selectionne, sinon rejeu a partir de l'etape choisie."""
    id_propre = (id_run or "").strip()
    if choix and choix.startswith(REPRISE):
        try:
            _DEPART_DU_RUN[id_propre] = point_de_reprise(id_propre).next[0]
        except (RepriseImpossible, IndexError):
            pass  # reprendre_pipeline affiche le message
        yield from reprendre_pipeline(id_run, sections_choisies)
    else:
        if ETAPES_REJOUABLES.get(choix):
            _DEPART_DU_RUN[id_propre] = ETAPES_REJOUABLES[choix]
        yield from rejouer_pipeline(id_run, choix, sections_choisies)


def texte_id(id_run) -> str:
    return id_run or ""


def choisir_run(ids, evt: gr.SelectData):
    """Clic sur une ligne de l'historique : ce run s'affiche en dessous.
    Sorties : id_run, texte de l'ID, vue du run, liens, plan, liste et bouton Relancer,
    4 boutons Telecharger, panneau « que faire », bouton « Relancer comme nouveau projet »."""
    ligne = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
    if ligne is None or ligne >= len(ids):
        return (gr.update(),) * 14
    id_run = ids[ligne]
    resultat = etat_du_run(id_run)
    if _est_le_run_qui_tourne(id_run):
        resultat = dict(resultat, _en_cours="en_cours")  # pas encore fini : EN COURS
    return (id_run, texte_id(id_run), vue_run(resultat), liens_application(resultat),
            plan_de_test_du_run(resultat), *relance_pour(id_run, resultat), *fichiers_du_run(resultat),
            panneau_du_run(id_run, resultat), bouton_nouveau_projet_pour(resultat), galerie_du_run(resultat))


# « Runs existants » : le resultat d'un run s'affiche quand on clique sur sa ligne
VUE_CHOISIR_UN_RUN = ('<div style="border:1px dashed #D1D5DB;border-radius:12px;padding:28px;'
                      'text-align:center;color:#6B7280;font-size:15px">'
                      "Clique sur un run dans la liste pour voir son resultat ici.</div>")
TEXTE_AUCUN_RUN_CHOISI = "Choisis d'abord un run dans la liste"


def charger_page():
    """Ouverture de la page : l'historique. Aucun run n'est choisi : son
    resultat s'affiche quand on clique sur sa ligne.
    Sorties : tableau, ids, id_run, texte de l'ID, etat, vue choisie, liens,
    plan, liste et bouton Relancer, 4 boutons Telecharger, panneau, bouton nouveau projet."""
    lignes, ids = runs_pour_tableau()
    return (tableau_runs(lignes), ids, gr.update(), "", gr.update(), VUE_CHOISIR_UN_RUN, "",
            gr.update(visible=False), gr.update(visible=True),
            gr.update(value=TEXTE_AUCUN_RUN_CHOISI, interactive=False, visible=True), *fichiers_du_run(None),
            "", gr.update(visible=False), gr.update(value=None, visible=False))


def _etat_pour_le_suivi(resultat):
    """Etat a afficher dans « Run en cours ». Au debut d'un run (ou d'une
    relance), avant la fin de la premiere etape, il n'y a pas encore d'etat
    pour ce run : on affiche quand meme le run comme EN COURS."""
    if not run_en_cours():
        return resultat
    id_actif = _run_actif.id_run
    if resultat and resultat.get("_en_cours") and resultat.get("id_run") == id_actif:
        return resultat
    evenements = getattr(_run_actif, "evenements", None)
    if evenements and not (resultat and resultat.get("id_run") == id_actif):
        # Run que cette page n'a pas lance (file d'attente, autre onglet) : son dernier etat
        noeud, etat = evenements[-1]
        return dict(etat, _en_cours=noeud)
    if resultat and resultat.get("_en_cours") and not id_actif:
        return resultat
    depart = _DEPART_DU_RUN.get(id_actif)
    base = None
    if resultat and id_actif and resultat.get("id_run") == id_actif:
        base = resultat
    elif id_actif and depart:
        # Relance alors que la page suivait un autre run (ou rien, apres un
        # rechargement) : on part de l'etat sauvegarde du run relance, sinon
        # l'affichage repartirait du Product Owner.
        base = etat_du_run(id_actif) or None
    elif id_actif:
        # Run lance par la file (reprise apres une pause) : son etat sauvegarde
        base = etat_du_run(id_actif) or None
    if base:
        # Relance : on garde les etapes d'avant, et on efface de l'affichage
        # l'etape relancee et les suivantes (leur ancien resultat n'est plus valable).
        etat = dict(base, id_run=id_actif, _en_cours="demarrage", _depart=depart)
        for cle in ("erreur", "etape", "succes", "demande_a_preciser"):
            etat.pop(cle, None)
        noeuds = [noeud for noeud, _, _ in ETAPES_BARRE]
        if depart in noeuds:
            for _, _, cle in ETAPES_BARRE[noeuds.index(depart):]:
                etat.pop(cle, None)
        return etat
    return {"id_run": id_actif, "_en_cours": "demarrage"}


# --- File d'attente (onglet « Run en cours ») ---

COULEURS_FILE = {EN_ATTENTE: ("#F1F5F9", "#475569"), EN_COURS: ("#FFF7ED", "#C2410C"),
                 TERMINE: ("#ECFDF5", "#047857"), ECHEC: ("#FEF2F2", "#B91C1C"),
                 ARRETE_MACHINE: ("#FEF2F2", "#B91C1C"), REMIS: ("#F1F5F9", "#6B7280"),
                 A_APPROUVER: ("#FFF7ED", "#C2410C"), ARRETE_MAIN: ("#FFF7ED", "#C2410C")}


# Ordre d'affichage : ce qui demande une action d'abord, l'historique ensuite
ORDRE_FILE = [EN_COURS, A_APPROUVER, ARRETE_MAIN, ARRETE_MACHINE, EN_ATTENTE, ECHEC, TERMINE, REMIS]
LIBELLES_FILE = {EN_COURS: "EN COURS", A_APPROUVER: "À APPROUVER", ARRETE_MAIN: "ARRÊTÉ", ARRETE_MACHINE: "ARRÊTÉ (MACHINE)",
                 EN_ATTENTE: "EN ATTENTE", ECHEC: "EN ÉCHEC", TERMINE: "TERMINÉ", REMIS: "REMIS DANS LA FILE"}


def resume_file() -> str:
    """Titre de la barre repliee : etat de la file et nombre de projets par statut."""
    elements = FILE.copie()
    if not elements:
        return "File d'attente · vide"
    n = lambda *statuts: sum(1 for e in elements if e.statut in statuts)
    morceaux = [("⏸ En pause" if FILE.en_pause else "▶ En marche")]
    for nombre, mot in ((n(EN_COURS), "en cours"), (n(A_APPROUVER), "à approuver"),
                        (n(ARRETE_MAIN, ARRETE_MACHINE), "arrêté(s)"), (n(EN_ATTENTE), "en attente"),
                        (n(ECHEC), "en échec"), (n(TERMINE), "terminé(s)")):
        if nombre:
            morceaux.append(f"{nombre} {mot}")
    return "File d'attente · " + " · ".join(morceaux)


def _bouton_ligne(action, texte, couleur, titre="") -> str:
    return (f'<button type="button" data-file-action="{action}" title="{_e(titre)}" style="min-height:32px;'
            f'padding:0 12px;border-radius:8px;border:1px solid {couleur};background:#FFFFFF;color:{couleur};'
            f'font:inherit;font-size:13px;font-weight:600;cursor:pointer">{texte}</button>')


def vue_file() -> str:
    """Contenu de la barre « File d'attente » : l'etat (et quoi faire si elle est en pause),
    puis un projet par ligne avec son statut et son bouton (Retirer, Remettre dans la file)."""
    elements = FILE.copie()
    if FILE.en_pause and FILE.raison_pause == "mise en pause a la main":
        etat = ('<div style="background:#FEF3C7;color:#92400E;border-radius:8px;padding:8px 12px;margin-bottom:8px">'
                '<b>⏸ En pause :</b> le run en cours va jusqu\'au bout, mais le projet suivant ne démarrera pas '
                'avant « Reprendre la file ».</div>')
    elif FILE.en_pause:
        etat = (f'<div style="background:#FEF3C7;color:#92400E;border-radius:8px;padding:8px 12px;margin-bottom:8px">'
                f'<b>⏸ En pause :</b> {_e(FILE.raison_pause)}. <b>A faire :</b> {_e(conseil(FILE.raison_pause))}, '
                'puis clique sur « Reprendre la file ».</div>')
    elif not elements:
        etat = ('<div style="color:#6B7280">Vide. Remplis « Nouveau projet », puis clique sur « Ajouter a la file '
                'd\'attente » : tu peux en ajouter plusieurs, ils passeront l\'un après l\'autre.</div>')
    else:
        etat = ""
    position, lignes = 0, ""
    for element in sorted(elements, key=lambda e: (ORDRE_FILE.index(e.statut) if e.statut in ORDRE_FILE else 99,
                                                   e.numero)):
        fond, couleur = COULEURS_FILE.get(element.statut, ("#F1F5F9", "#475569"))
        if element.statut == EN_ATTENTE:
            position += 1
        rang = str(position) if element.statut == EN_ATTENTE else ""
        if element.statut == EN_ATTENTE:
            action = _bouton_ligne(f"retirer:{element.numero}", "Retirer", "#6B7280", "Sortir ce projet de la file")
        elif element.statut == ECHEC:
            action = _bouton_ligne(f"remettre:{element.numero}", "↻ Remettre dans la file", "#1F49C7", info_remettre())
        else:
            action = ""
        ident = f'<div style="color:#9CA3AF;font-size:12px">{_e(element.id_run)}</div>' if element.id_run else ""
        lignes += (
            '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;padding:8px 10px;'
            'border:1px solid #EEEEE8;border-radius:10px">'
            f'<span style="width:20px;color:#6B7280;font-size:13px">{rang}</span>'
            f'<div style="min-width:200px"><b style="font-size:14px">{_e(element.titre)}</b>{ident}</div>'
            f'{_puce(LIBELLES_FILE.get(element.statut, element.statut), fond, couleur)}'
            f'<span style="flex:1;min-width:160px;font-size:13px;color:#4B5563">{_e(element.message)}</span>'
            f'{action}</div>')
    liste = f'<div style="display:flex;flex-direction:column;gap:6px">{lignes}</div>' if lignes else ""
    return f"{etat}{liste}"


def controles_file():
    """Sorties : barre (titre), contenu, bouton pause/reprise, bouton « Vider la file… »."""
    attente = any(e.statut == EN_ATTENTE for e in FILE.copie())
    termines = any(e.statut in (TERMINE, ECHEC, REMIS) for e in FILE.copie())
    a_reprendre = FILE.en_pause or any(e.statut in (ARRETE_MAIN, ARRETE_MACHINE) for e in FILE.copie())
    return (gr.update(label=resume_file()), vue_file(),
            gr.update(value="▶ Reprendre la file" if a_reprendre else "⏸ Mettre la file en pause",
                      variant="primary" if a_reprendre else "secondary"),
            gr.update(visible=attente or termines,
                      value="Vider la file…" if attente else "Effacer les terminés…"))


def ajouter_a_la_file(titre, description, utilisateurs, fonctionnalites, structure):
    """Bouton « Ajouter a la file d'attente ». Sorties : message, vue de la file."""
    erreur_validation = valider_besoin(titre, description, utilisateurs, fonctionnalites, structure)
    if erreur_validation:
        return alerte_depuis_texte(f"⚠️ Entree refusee : {erreur_validation}"), vue_file()
    return _ajouter_besoin(collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure))


def _projet_en_cours(titre: str) -> bool:
    """Le run qui tourne en ce moment est-il ce projet ? (relance : reconnu par son ID)"""
    run = _run_actif
    if run is None or run.termine:
        return False
    if getattr(run, "titre", ""):
        return meme_projet(run.titre, titre)
    slug = re.sub(r"[^a-z0-9]+", "-", titre.lower()).strip("-")[:30]
    return bool(slug) and (run.id_run or "").startswith(slug + "-")


def _ajouter_besoin(besoin: BesoinUtilisateur):
    if _projet_en_cours(besoin.titre_projet):
        return alerte_depuis_texte(f"⚠️ « {besoin.titre_projet} » est deja en cours : il n'est pas ajoute "
                                   "a la file une deuxieme fois."), vue_file()
    try:
        element = FILE.ajouter(besoin)
    except ProjetDejaDansLaFile as e:
        return alerte_depuis_texte(f"⚠️ {e}"), vue_file()
    position = sum(1 for e in FILE.copie() if e.statut in (EN_ATTENTE, EN_COURS))
    message = (f"✔ « {element.titre} » ajoute a la file (position {position}). "
               "Tu peux remplir un autre projet et l'ajouter aussi.")
    if FILE.en_pause:
        message += " La file est en pause : voir « Run en cours »."
    return (f'<div style="border:1px solid #A7F3D0;background:#ECFDF5;color:#065F46;border-radius:10px;'
            f'padding:10px 14px;font-size:14px">{_e(message)}</div>'), vue_file()


# --- Analyse de la demande avant le lancement (onglet « Nouveau projet ») ---
# Lancer / Ajouter a la file : le Product Owner analyse d'abord la demande.
# Claire : le run part (ou entre dans la file). Ambigue : il propose 2 ou 3 scenarios,
# l'utilisateur en choisit un (il remplit le formulaire), le relit puis relance.
# Trop vague, ou « Aucun ne me convient » : ses questions, l'utilisateur complete le formulaire.
# Une demande floue n'entre donc jamais dans la file, et ne consomme aucun run.

LETTRES = "ABC"
STYLE_PANNEAU = "border-radius:12px;padding:12px 16px;margin-top:10px;font-size:14px;"


def _champs(titre, description, utilisateurs, fonctionnalites, structure) -> list[str]:
    return [(v or "").strip() for v in (titre, description, utilisateurs, fonctionnalites, structure)]


def _origine(besoin: BesoinUtilisateur) -> str:
    return (f"demande d'origine « {besoin.titre_projet} » : {besoin.description} ; utilisateurs : "
            f"{besoin.utilisateurs_cibles} ; fonctionnalites : {', '.join(besoin.fonctionnalites_cles)}")


def _panneau_attente() -> str:
    return (f'<div style="{STYLE_PANNEAU}border:1px solid #FDBA74;background:#FFFBF5;color:#7C2D12">'
            "⏳ Le Product Owner analyse ta demande avant de lancer le run (quelques secondes)...</div>")


def _panneau_message(texte, fond="#FFFBEB", bord="#FCD34D", couleur="#78350F") -> str:
    return (f'<div style="{STYLE_PANNEAU}border:1px solid {bord};background:{fond};color:{couleur}">'
            f"{texte}</div>")


def _liste(elements) -> str:
    return "<ul style=\"margin:6px 0 0 18px\">" + "".join(f"<li>{_e(x)}</li>" for x in elements) + "</ul>"


def panneau_scenarios(analyse: AnalyseDemande) -> str:
    cartes = ""
    for i, sc in enumerate(analyse.scenarios):
        cartes += (
            '<div style="border:1px solid #E5E7EB;border-radius:10px;padding:10px 14px;margin-top:8px;'
            'background:#FFFFFF;color:#111827">'
            f'<b>Scenario {LETTRES[i]} — {_e(sc.nom_court or sc.titre_projet)}</b>'
            f'<div style="color:#6B7280;font-size:13px;margin-top:2px">{_e(sc.difference)}</div>'
            f'<div style="margin-top:6px">{_e(sc.description)}</div>'
            f'<div style="margin-top:4px;font-size:13px"><b>Pour :</b> {_e(sc.utilisateurs_cibles)}</div>'
            f'<div style="font-size:13px"><b>Fonctionnalites :</b> {_e(", ".join(sc.fonctionnalites_cles))}</div>'
            "</div>")
    manques = f"<div style=\"margin-top:4px\">Ce qui manque : {_e(', '.join(analyse.manques))}.</div>" if analyse.manques else ""
    return _panneau_message(
        "<b>Ta demande peut se comprendre de plusieurs facons.</b> Aucun run n'est lance : choisis le scenario "
        "le plus proche de ce que tu veux. Il remplira le formulaire, tu pourras le modifier avant de lancer."
        f"{manques}{cartes}")


INTRO_TROP_VAGUE = ("<b>Ta demande est trop vague pour lancer un run.</b> Sans plus de details, le Product Owner "
                    "devrait inventer l'application, et le run produirait sans doute autre chose que ce que tu veux.")
INTRO_AUCUN_SCENARIO = ("<b>Aucun scenario ne convient : decris plus precisement ce que tu veux.</b> "
                        "Aucun run n'est lance.")


def panneau_questions(analyse: AnalyseDemande, intro: str = INTRO_TROP_VAGUE) -> str:
    manques = f"<div style=\"margin-top:6px\">Ce qui manque : {_e(', '.join(analyse.manques))}.</div>" if analyse.manques else ""
    return _panneau_message(
        intro +
        f"{manques}<div style=\"margin-top:8px\">Complete le formulaire en repondant a ces questions, "
        f"puis relance :</div>{_liste(analyse.questions or QUESTIONS_PAR_DEFAUT)}",
        fond="#FEF2F2", bord="#FCA5A5", couleur="#7F1D1D")


def _boutons_scenarios(analyse: AnalyseDemande | None) -> list:
    """Mises a jour des 3 boutons de scenario puis du bouton « Aucun ne me convient »."""
    scenarios = analyse.scenarios if analyse else []
    boutons = [gr.update(visible=i < len(scenarios),
                         value=f"Choisir {LETTRES[i]} : {scenarios[i].nom_court or scenarios[i].titre_projet}"
                         if i < len(scenarios) else "")
               for i in range(len(LETTRES))]
    return boutons + [gr.update(visible=bool(scenarios))]


def analyser_avant_lancement(titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli):
    """Decide si la demande peut partir. Renvoie (besoin pret a lancer ou None, panneau HTML,
    analyse a garder pour les boutons ou None)."""
    erreur_validation = valider_besoin(titre, description, utilisateurs, fonctionnalites, structure)
    if erreur_validation:
        return None, _panneau_message(f"⚠️ Entree refusee : {_e(erreur_validation)}"), None
    besoin = collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure)
    if not analyse_active():
        return besoin, "", None
    champs = _champs(titre, description, utilisateurs, fonctionnalites, structure)
    # Scenario choisi et non modifie : deja analyse, on ne repaie pas l'analyse
    if scenario_rempli and scenario_rempli.get("champs")[:4] == champs[:4]:
        return besoin.model_copy(update={"demande_verifiee": True,
                                         "origine": scenario_rempli["origine"]}), "", None
    try:
        analyse = analyser_demande(besoin)
        verifiee = True
    except Exception as e:  # Claude injoignable, limite du compte... : les regles seules jugent
        logger.warning("Analyse de la demande impossible (%s : %s) : regles seules", type(e).__name__, e)
        analyse, verifiee = analyse_par_les_regles(besoin), False
    if analyse.clarte == "ambigue":
        return None, panneau_scenarios(analyse), analyse
    if analyse.clarte == "vague":
        return None, panneau_questions(analyse), analyse
    origine = ""
    if scenario_rempli:
        origine = scenario_rempli["origine"] + " ; scenario modifie ensuite par l'utilisateur"
    # verifiee=False (Claude n'a pas repondu) : le pipeline refera l'analyse au debut du run
    return besoin.model_copy(update={"demande_verifiee": verifiee, "origine": origine}), "", None


def _preparer(action, titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli):
    """Premiere moitie des boutons « Lancer » et « Ajouter a la file ». Sorties : panneau,
    analyse, besoin pret (dict ou None), scenario rempli, onglets, 3 boutons de scenario,
    bouton « Aucun »."""
    if action == "lancer" and run_en_cours() and not valider_besoin(
            titre, description, utilisateurs, fonctionnalites, structure):
        # Un run tourne deja : inutile de payer l'analyse, _lancer affichera le message habituel
        besoin = collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure)
        yield ("", None, besoin.model_dump(), gr.update(), gr.Tabs(selected="en_cours"),
               *_boutons_scenarios(None))
        return
    yield _panneau_attente(), None, None, gr.update(), gr.update(), *_boutons_scenarios(None)
    besoin, panneau, analyse = analyser_avant_lancement(
        titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli)
    if besoin is not None:
        # Demande acceptee : le scenario choisi est consomme
        yield ("", None, besoin.model_dump(), None,
               gr.Tabs(selected="en_cours") if action == "lancer" else gr.update(), *_boutons_scenarios(None))
        return
    etat_analyse = None
    if analyse is not None:
        # La demande d'origine accompagne l'analyse : elle sera notee dans le run si un scenario est choisi
        etat_analyse = dict(analyse.model_dump(), _origine=_origine(
            collecter_besoin(titre, description, utilisateurs, fonctionnalites, structure)))
    yield panneau, etat_analyse, None, gr.update(), gr.update(), *_boutons_scenarios(analyse)


def preparer_lancement(titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli):
    yield from _preparer("lancer", titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli)


def preparer_ajout_file(titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli):
    yield from _preparer("file", titre, description, utilisateurs, fonctionnalites, structure, scenario_rempli)


def lancer_si_pret(besoin_pret, sections_choisies, relire=True):
    """Seconde moitie de « Lancer » : demarre le run si l'analyse l'a accepte."""
    if not besoin_pret:
        yield tuple(gr.update() for _ in range(6))
        return
    yield from _lancer(BesoinUtilisateur(**dict(besoin_pret, relire_user_stories=bool(relire))), sections_choisies)


def ajouter_si_pret(besoin_pret, relire=True):
    """Seconde moitie de « Ajouter a la file ». Sorties : message, vue de la file."""
    if not besoin_pret:
        return "", vue_file()
    return _ajouter_besoin(BesoinUtilisateur(**dict(besoin_pret, relire_user_stories=bool(relire))))


MAX_QUESTIONS = 5


def _en_attente(resultat) -> bool:
    return bool(resultat) and statut_du_run(resultat) == "A APPROUVER" and not run_archive(resultat)


def approbation_pour(texte_id):
    """« Runs existants » : bouton pour ouvrir le run dans « Run en cours », seulement pour un
    run qui attend une decision humaine (et dont output/ est toujours le sien) : relecture des
    user stories, ou remarques de securite a decider (« Valider mes choix » y est)."""
    id_run = (texte_id or "").strip()
    etat = etat_du_run(id_run) if id_run else {}
    if run_en_cours() or not etat or run_archive(etat):
        return gr.update(visible=False)
    if _en_attente(etat):
        return gr.update(visible=True, value="Relire dans « Run en cours »")
    if statut_du_run(etat) == "A DECIDER":
        return gr.update(visible=True, value="Décider et continuer dans « Run en cours »")
    return gr.update(visible=False)


def ouvrir_relecture(id_run):
    """Clic sur « Relire dans Run en cours » : ce run s'affiche dans « Run en cours »."""
    id_run = (id_run or "").strip()
    return (etat_du_run(id_run) if id_run else gr.update()), gr.Tabs(selected="en_cours")


def questions_pour(resultat):
    """« Run en cours » : les questions du Product Owner (un choix par question) et le
    bouton pour approuver. Le bloc reste replie : le bouton « Repondre aux questions »,
    juste sous la carte Product Owner, l'ouvre. Sorties : bloc, texte, MAX_QUESTIONS
    choix, bouton « Valider », bouton « Repondre »."""
    if not _en_attente(resultat):
        return (gr.update(visible=False), "", *(gr.update(visible=False) for _ in range(MAX_QUESTIONS)),
                gr.update(), gr.update(visible=False))
    questions = (getattr(resultat.get("user_stories"), "questions", None) or [])[:MAX_QUESTIONS]
    choix = []
    for q in questions:
        retenu = q.options[q.choix] if 0 <= q.choix < len(q.options) else None
        etiquette = f"{', '.join(q.user_stories)} · {q.question}" if q.user_stories else q.question
        choix.append(gr.update(visible=True, choices=q.options, value=retenu, label=etiquette))
    choix += [gr.update(visible=False) for _ in range(MAX_QUESTIONS - len(questions))]
    if questions:
        texte = (f"**Le Product Owner te pose {len(questions)} question(s).** Il a fait ces choix seul, "
                 "parce que ta demande ne les précisait pas. L'option cochée est celle qu'il a appliquée : "
                 "change-la si besoin. Plus bas, vérifie les user stories, puis valide.")
    else:
        texte = ("**Aucune question du Product Owner.** Vérifie les user stories ci-dessous, puis valide.")
    bouton = "Valider et continuer"
    ouvrir = (f"Répondre aux {len(questions)} question(s) du Product Owner ▾" if questions
              else "Relire et approuver les user stories ▾")
    return gr.update(visible=False), texte, *choix, gr.update(value=bouton), gr.update(visible=True, value=ouvrir)


def ouvrir_questions():
    """« Repondre aux questions » : les questions s'ouvrent sous la carte Product Owner."""
    return gr.update(visible=True), gr.update(visible=False)


def replier_questions():
    """« Replier » : les questions se referment, le bouton revient."""
    return gr.update(visible=False), gr.update(visible=True)


def _cle_revue(resultat) -> str:
    """Les decisions en cours restent tant que le run et ses user stories ne changent pas."""
    sortie = (resultat or {}).get("user_stories")
    stories = getattr(sortie, "user_stories", None) or []
    return f"{(resultat or {}).get('id_run', '')}|" + "|".join(f"{getattr(us, 'id', '')}:{getattr(us, 'titre', '')}"
                                                              for us in stories)


def vue_revue_us(resultat, decisions) -> str:
    """Les user stories a approuver, une ligne chacune, avec ses boutons (Refuser, Modifier)."""
    sortie = (resultat or {}).get("user_stories")
    stories = getattr(sortie, "user_stories", None) or []
    d = appro.normaliser(decisions)

    def badge(texte, fond, couleur):
        return (f'<span style="font-size:12px;font-weight:600;padding:2px 8px;border-radius:999px;'
                f'background:{fond};color:{couleur};white-space:nowrap">{texte}</span>')

    def bouton(action, texte, couleur="#374151"):
        return (f'<button type="button" data-us-action="{action}" style="min-height:30px;padding:0 10px;'
                f'border-radius:8px;border:1px solid #D1D5DB;background:#FFFFFF;color:{couleur};font:inherit;'
                f'font-size:13px;cursor:pointer">{texte}</button>')

    lignes = []
    for us in stories:
        refusee, modifiee = us.id in d["refusees"], us.id in d["modifiees"]
        description = d["modifiees"][us.id].get("description") if modifiee else us.description
        if refusee:
            etat, boutons = badge("Refusée", "#FEF2F2", "#B91C1C"), bouton(f"annuler:{us.id}", "Annuler le refus")
        elif modifiee:
            etat = badge("Modifiée", "#EFF6FF", "#1D4ED8")
            boutons = bouton(f"modifier:{us.id}", "✎ Modifier") + bouton(f"annuler:{us.id}", "Annuler")
        else:
            etat = badge("Confirmée", "#ECFDF5", "#047857")
            boutons = bouton(f"refuser:{us.id}", "✕ Refuser", "#B91C1C") + bouton(f"modifier:{us.id}", "✎ Modifier")
        barre = "text-decoration:line-through;color:#9CA3AF" if refusee else ""
        lignes.append(
            f'<div style="border:1px solid #E5E7EB;border-radius:10px;padding:8px 12px;margin-bottom:6px;background:#FFFFFF">'
            f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><b>{_e(us.id)}</b>'
            f'<span style="{barre}">{_e(us.titre)}</span>{etat}<span style="flex:1"></span>{boutons}</div>'
            f'<div style="font-size:13px;color:#6B7280;margin-top:4px;{barre}">{_e(description)}</div></div>')
    for i, (identifiant, ajout) in enumerate(zip(appro.ids_des_ajouts(sortie, d), d["ajoutees"])):
        criteres = ("critères : le Product Owner les écrit" if ajout.get("po")
                    else f"{len(ajout.get('criteres') or [])} critère(s)")
        lignes.append(
            f'<div style="border:1px dashed #93C5FD;border-radius:10px;padding:8px 12px;margin-bottom:6px;background:#FFFFFF">'
            f'<div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap"><b>{_e(identifiant)}</b>'
            f'<span>{_e(ajout["titre"])}</span>{badge("Ajoutée", "#EFF6FF", "#1D4ED8")}'
            f'<span style="font-size:12px;color:#6B7280">{criteres}</span><span style="flex:1"></span>'
            f'{bouton(f"retirer:{i}", "Retirer")}</div>'
            f'<div style="font-size:13px;color:#6B7280;margin-top:4px">{_e(ajout.get("description") or "")}</div></div>')
    return "".join(lignes)


def _resume_revue(resultat, decisions) -> str:
    sortie = (resultat or {}).get("user_stories")
    if not getattr(sortie, "user_stories", None):
        return ""
    d = appro.normaliser(decisions)
    ensuite = ("Ensuite : le Product Owner écrit les critères des user stories ajoutées, puis le run s'arrête "
               "de nouveau pour une dernière relecture." if appro.renvoyer_au_po(d)
               else "Ensuite : tes changements sont appliqués tels quels et le run repart à l'Architect."
               if appro.a_des_changements(d) else "Ensuite : le run repart à l'Architect.")
    return f"**{appro.resume(sortie, d)}** · {ensuite}"


def revue_pour(resultat, decisions):
    """« Run en cours » : la liste des user stories a approuver. Sorties : decisions,
    liste, resume, editeur (ferme)."""
    if not _en_attente(resultat):
        return None, "", "", gr.update(visible=False)
    cle = _cle_revue(resultat)
    if not isinstance(decisions, dict) or decisions.get("cle") != cle:
        decisions = {"cle": cle, **appro.decisions_vides()}
    return decisions, vue_revue_us(resultat, decisions), _resume_revue(resultat, decisions), gr.update()


def _story(resultat, identifiant):
    sortie = (resultat or {}).get("user_stories")
    return next((us for us in getattr(sortie, "user_stories", None) or [] if us.id == identifiant), None)


def action_us(valeur, resultat, decisions):
    """Clic sur un bouton d'une user story. Sorties : decisions, liste, resume, editeur,
    titre de l'editeur, description, criteres, user story en edition."""
    d = {"cle": (decisions or {}).get("cle", _cle_revue(resultat)), **appro.normaliser(decisions)}
    action, _, cible = (valeur or "").partition(":")
    rien = (gr.update(), gr.update(), gr.update(), gr.update(), "")
    if action == "modifier":
        us = _story(resultat, cible)
        if us is None:
            return d, vue_revue_us(resultat, d), _resume_revue(resultat, d), *rien
        modif_en_cours = d["modifiees"].get(cible, {})
        return (d, vue_revue_us(resultat, d), _resume_revue(resultat, d), gr.update(visible=True),
                f"**Modifier {us.id}** · {us.titre}", modif_en_cours.get("description") or us.description,
                "\n".join(modif_en_cours.get("criteres") or us.criteres_acceptation), cible)
    if action == "refuser" and cible not in d["refusees"]:
        d["refusees"].append(cible)
    elif action == "annuler":
        d["refusees"] = [i for i in d["refusees"] if i != cible]
        d["modifiees"].pop(cible, None)
    elif action == "retirer" and cible.isdigit() and int(cible) < len(d["ajoutees"]):
        d["ajoutees"].pop(int(cible))
    return (d, vue_revue_us(resultat, d), _resume_revue(resultat, d), gr.update(visible=False),
            gr.update(), gr.update(), gr.update(), "")


def enregistrer_modification_us(identifiant, description, criteres, resultat, decisions):
    """« Enregistrer » dans l'editeur. Sorties : decisions, liste, resume, editeur, message."""
    d = {"cle": (decisions or {}).get("cle", _cle_revue(resultat)), **appro.normaliser(decisions)}
    if not identifiant or not (description or "").strip():
        return d, gr.update(), gr.update(), gr.update(), "⚠️ Écris une description."
    d["modifiees"][identifiant] = {"description": description.strip(), "criteres": appro.criteres_depuis_texte(criteres)}
    d["refusees"] = [i for i in d["refusees"] if i != identifiant]
    return d, vue_revue_us(resultat, d), _resume_revue(resultat, d), gr.update(visible=False), ""


def ajouter_us(titre, description, criteres, laisser_po, resultat, decisions):
    """« Ajouter » une user story. Sorties : decisions, liste, resume, message, titre,
    description, criteres (vides apres l'ajout)."""
    d = {"cle": (decisions or {}).get("cle", _cle_revue(resultat)), **appro.normaliser(decisions)}
    titre, liste = (titre or "").strip(), appro.criteres_depuis_texte(criteres)
    if not titre:
        return d, gr.update(), gr.update(), "⚠️ Écris un titre.", gr.update(), gr.update(), gr.update()
    if not liste and not laisser_po:
        return (d, gr.update(), gr.update(), "⚠️ Écris au moins un critère, ou laisse le Product Owner les écrire.",
                gr.update(), gr.update(), gr.update())
    d["ajoutees"].append({"titre": titre, "description": (description or "").strip(), "criteres": liste,
                          "po": bool(laisser_po and not liste)})
    return d, vue_revue_us(resultat, d), _resume_revue(resultat, d), "✔ User story ajoutée à la liste.", "", "", ""


def precisions_depuis_reponses(questions, reponses) -> str:
    """Les reponses qui changent le choix du Product Owner, en une consigne pour lui."""
    lignes = []
    for q, reponse in zip(questions, reponses):
        if reponse and 0 <= q.choix < len(q.options) and reponse != q.options[q.choix]:
            stories = f" ({', '.join(q.user_stories)})" if q.user_stories else ""
            lignes.append(f"- {q.question}{stories} : {reponse}")
    if not lignes:
        return ""
    return ("decisions de l'utilisateur, a appliquer en ne changeant que les user stories concernees :\n"
            + "\n".join(lignes))


def valider_reponses(resultat, sections_choisies, decisions, *reponses):
    """« Valider et continuer » : les user stories refusees, modifiees ou ajoutees sont
    appliquees telles quelles et le run reprend a l'Architect. Si une reponse change un
    choix du Product Owner, ou si une user story ajoutee attend ses criteres, le Product
    Owner refait les user stories (puis le run s'arrete de nouveau pour relire)."""
    id_run = (resultat or {}).get("id_run", "")
    sortie = (resultat or {}).get("user_stories")
    questions = (getattr(sortie, "questions", None) or [])[:MAX_QUESTIONS]
    precisions_q = precisions_depuis_reponses(questions, reponses)
    d = appro.normaliser(decisions)
    if not getattr(sortie, "user_stories", None):
        d = appro.decisions_vides()
    nouvelles = appro.appliquer(sortie, d) if appro.a_des_changements(d) else None
    if nouvelles is not None and not nouvelles.user_stories:
        yield ("⚠️ Garde au moins une user story (ou ajoutes-en une).", gr.update(), gr.update(),
               *_boutons(True), id_run)
        return
    renvoyer = appro.renvoyer_au_po(d, precisions_q)
    precisions = "\n".join(x for x in (precisions_q, appro.precisions(sortie, d) if nouvelles else "") if x)
    try:
        preparer_approbation(id_run, precisions, user_stories=nouvelles, renvoyer_po=renvoyer)
    except RepriseImpossible as e:
        yield f"⚠️ Approbation impossible : {e}", gr.update(), gr.update(), *_boutons(True), id_run
        return
    _DEPART_DU_RUN[id_run] = "po" if renvoyer else "architect"
    yield from reprendre_pipeline(id_run, sections_choisies)


def choisir_scenario(numero, analyse_dict):
    """Bouton « Choisir A/B/C » : le scenario remplit le formulaire. Sorties : titre, description,
    utilisateurs, fonctionnalites, scenario rempli, panneau, 3 boutons, bouton « Aucun »."""
    analyse = AnalyseDemande(**analyse_dict) if analyse_dict else None
    if not analyse or numero >= len(analyse.scenarios):
        return (*(gr.update() for _ in range(4)), None, "", *_boutons_scenarios(None))
    sc: ScenarioDemande = analyse.scenarios[numero]
    fonctionnalites = ", ".join(f.replace(",", " ") for f in sc.fonctionnalites_cles)
    champs = [sc.titre_projet, sc.description, sc.utilisateurs_cibles, fonctionnalites]
    origine = (f"scenario {LETTRES[numero]} choisi parmi {len(analyse.scenarios)} proposes par le Product Owner"
               f" ({_origine_courte(analyse_dict)})")
    panneau = _panneau_message(
        f"✔ Scenario {LETTRES[numero]} rempli dans le formulaire. Relis-le, modifie-le si besoin, "
        "puis clique sur « Lancer le pipeline » ou « Ajouter a la file d'attente ».",
        fond="#ECFDF5", bord="#A7F3D0", couleur="#065F46")
    return (*champs, {"champs": champs, "origine": origine}, panneau, *_boutons_scenarios(None))


def _origine_courte(analyse_dict) -> str:
    return analyse_dict.get("_origine", "") or "demande d'origine non conservee"


def aucun_scenario(analyse_dict):
    """« Aucun ne me convient » : les questions du PO. Sorties : panneau, scenario rempli, boutons."""
    analyse = AnalyseDemande(**analyse_dict) if analyse_dict else AnalyseDemande(clarte="vague")
    return (panneau_questions(analyse, INTRO_AUCUN_SCENARIO),
            None, *_boutons_scenarios(None))


def basculer_pause_file():
    """Un seul bouton : met la file en pause, ou la reprend (et reprend un run arrete)."""
    if FILE.en_pause or any(e.statut in (ARRETE_MAIN, ARRETE_MACHINE) for e in FILE.copie()):
        FILE.reprendre()
    else:
        FILE.mettre_en_pause()
    return controles_file()


def vider_la_file():
    """« Oui, vider » : retire les projets en attente et efface les termines de la liste."""
    FILE.vider()
    FILE.retirer_les_termines()
    return controles_file()


def rafraichir_file():
    """Toutes les 5 s : la barre « File d'attente » (titre, contenu, boutons). Un projet
    « a approuver » deja approuve depuis « Run en cours » n'y reste pas affiche comme tel."""
    FILE.approbations_faites(lambda id_run: en_attente_d_approbation(id_run) or en_attente_de_decision(id_run))
    return controles_file()


def suivre_approbation(resultat):
    """Toutes les 5 s : quand aucun run ne tourne et que « Run en cours » montre encore un
    run « EN COURS » (fini depuis) ou rien, il affiche le run qui attend l'approbation
    (lance par la file, par exemple). Pas besoin de passer par « Runs existants »."""
    if run_en_cours() or (resultat and not resultat.get("_en_cours")):
        return gr.update()
    candidats = [resultat.get("id_run")] if resultat and resultat.get("id_run") else []
    candidats += [e.id_run for e in reversed(FILE.copie()) if e.statut == A_APPROUVER and e.id_run]
    for id_run in candidats:
        etat = etat_du_run(id_run)
        if _en_attente(etat) or (statut_du_run(etat) == "A DECIDER" and not run_archive(etat)):
            return dict(etat, id_run=id_run)
    if resultat and resultat.get("id_run"):
        etat = etat_du_run(resultat["id_run"])
        if etat:
            return dict(etat, id_run=resultat["id_run"])
    return gr.update()


def decision_pour(resultat):
    """« Run en cours » : la ligne « Valider mes choix et continuer », pendant la pause « a decider »."""
    en_pause = bool(resultat) and statut_du_run(resultat) == "A DECIDER" and not run_archive(resultat)
    if not en_pause or run_en_cours():
        return gr.update(visible=False), ""
    remarques = a_decider(resultat.get("rapport_securite"))
    choix = decisions_securite.lire_choix(resultat.get("id_run", ""))
    envoi = sum(1 for c in choix.values() if c["decision"] == "envoyee")
    ignore = sum(1 for c in choix.values() if c["decision"] == "ignoree")
    reste = max(0, len(remarques) - envoi - ignore)
    texte = (f"**Sécurité : {len(remarques)} remarque(s) à décider.** {envoi} à envoyer · {ignore} à ignorer · "
             f"{reste} sans choix (gardée dans le rapport, non corrigée). Choisis sur chaque carte "
             "(« Voir le détail » de la carte Sécurité), puis valide.")
    return gr.update(visible=True), texte


def valider_decision_securite(resultat, sections_choisies, tout_ignorer=False):
    """« Valider mes choix et continuer » (ou « Tout ignorer et continuer ») : tes choix vont
    au run, qui reprend : corrections choisies, nouvelle verification, puis Agent E2E."""
    id_run = (resultat or {}).get("id_run", "")
    choix = decisions_securite.lire_choix(id_run)
    if tout_ignorer:
        choix = {r.id: {"decision": "ignoree", "note": "tout ignoré pendant la pause"}
                 for r in a_decider((resultat or {}).get("rapport_securite"))}
    try:
        preparer_decision_securite(id_run, choix)
    except RepriseImpossible as e:
        yield f"⚠️ Décision impossible : {e}", gr.update(), gr.update(), *_boutons(True), id_run
        return
    decisions_securite.effacer_choix(id_run)
    _DEPART_DU_RUN[id_run] = "generation_e2e"
    yield from reprendre_pipeline(id_run, sections_choisies)


def action_remarque(valeur, resultat, id_choisi):
    """Bouton d'une remarque de securite de Claude. valeur : "envoyee|run|R1|" ou
    "ignoree|run|R1|raison". Sorties : le run suivi (Run en cours) et le run choisi
    (Runs existants), redessines s'il s'agit de ce run."""
    morceaux = (valeur or "").split("|", 3)
    if len(morceaux) < 3:
        return gr.update(), gr.update()
    decision, id_run, id_remarque = morceaux[:3]
    note = morceaux[3] if len(morceaux) > 3 else ""
    if decision in ("envoyee", "ignoree") and en_attente_de_decision(id_run):
        # Pause « a decider » : un bouton reste d'un affichage d'avant la pause compte aussi
        # comme un choix (rien n'est corrige tout de suite, et le choix n'est pas perdu)
        decision = f"choix_{decision}"
        gr.Info(f"Choix noté pour {id_remarque}. Valide en haut de « Run en cours » quand tu as fini.")
    if decision.startswith("choix_"):
        # Pause « a decider » : on note seulement le choix ; rien n'est corrige avant la validation
        if not en_attente_de_decision(id_run):
            gr.Warning("Ce run n'attend plus de décision.")
            return gr.update(), gr.update()
        decisions_securite.choisir(id_run, id_remarque, decision.removeprefix("choix_"), note)
        suivi = (dict(resultat, _redessine=time.time())  # valeur differente : Gradio redessine la page
             if resultat and resultat.get("id_run") == id_run else gr.update())
        choisi = vue_run(etat_du_run(id_run)) if (id_choisi or "").strip() == id_run else gr.update()
        return suivi, choisi
    if run_en_cours():
        gr.Warning("Un run tourne : attends sa fin avant de décider (il utilise le dossier output/).")
        return gr.update(), gr.update()
    etat = etat_du_run(id_run)
    if not etat:
        gr.Warning("Run introuvable.")
        return gr.update(), gr.update()
    if decision == "envoyee" and run_archive(etat):
        gr.Warning("Les fichiers de ce run ont été archivés par un run plus récent : rien n'est corrigé.")
        return gr.update(), gr.update()
    try:
        message = decisions_securite.decider(etat, id_remarque, decision, note)
    except Exception as e:  # la correction par Claude peut echouer (limite, reseau)
        gr.Warning(f"La correction a échoué : {str(e)[:300]}")
        return gr.update(), gr.update()
    gr.Info(message)
    suivi = (dict(resultat, _redessine=time.time())  # valeur differente : Gradio redessine la page
             if resultat and resultat.get("id_run") == id_run else gr.update())
    choisi = vue_run(etat_du_run(id_run)) if (id_choisi or "").strip() == id_run else gr.update()
    return suivi, choisi


def action_file(valeur):
    """Bouton d'une ligne de la file (envoye par le JavaScript) : « retirer:<n> » ou
    « remettre:<n> »."""
    action, _, numero = (valeur or "").partition(":")
    if numero.isdigit():
        if action == "retirer":
            FILE.retirer(int(numero))
        elif action == "remettre":
            FILE.remettre(int(numero))
    return controles_file()


# --- Arreter et reprendre un run depuis « Run en cours » ---
# Liste « S'arreter apres l'etape » + bouton « Programmer l'arret », ou clic sur une
# etape de la barre (rond rouge ⏸). Une fois arrete : « Reprendre a ... » + confirmation.

def _libelle_barre(noeud) -> str:
    return next((libelle for n, libelle, _ in ETAPES_BARRE if n == noeud), noeud or "")


def _etapes_ou_arreter(resultat) -> list[str]:
    """Etapes apres lesquelles on peut encore s'arreter : celle en cours et les suivantes,
    sauf la derniere (apres elle, le run est fini)."""
    etats = etats_des_etapes(_etat_pour_le_suivi(resultat))
    return [libelle for i, (libelle, etat, _) in enumerate(etats)
            if etat in ("en_cours", "attente") and i < len(ETAPES_BARRE) - 1]


def controle_arret(resultat, choix=None, choix_affiches=None, valeur_voulue=None):
    """Barre « S'arreter apres l'etape » : visible pendant un run (des que son ID est
    connu). Sorties : barre, liste, bouton, liste des choix affiches (pour ne pas
    redessiner la liste quand rien n'a change : elle se refermerait sous la souris)."""
    run = _run_actif
    if not run_en_cours() or not run.id_run:
        return gr.update(visible=False), gr.update(), gr.update(), choix_affiches
    choix_possibles = _etapes_ou_arreter(resultat)
    if arret_demande(run.id_run):
        cible = arret_cible(run.id_run)
        valeur = _libelle_barre(cible) if cible else (choix_possibles[0] if choix_possibles else None)
        if valeur and valeur not in choix_possibles:
            # L'etape d'arret vient de finir (le run s'arrete) : elle reste affichee, sinon
            # Gradio refuse une valeur absente de la liste (« not in the list of choices »)
            choix_possibles = [valeur, *choix_possibles]
        bouton = gr.update(value="✕ Annuler l'arrêt", variant="secondary")
    else:
        voulue = valeur_voulue or choix
        valeur = voulue if voulue in choix_possibles else (choix_possibles[0] if choix_possibles else None)
        bouton = gr.update(value="⏸ Programmer l'arrêt", variant="stop")
    if choix_possibles == choix_affiches and valeur == choix:
        liste = gr.update()
    else:
        liste = gr.update(choices=choix_possibles, value=valeur)
    return gr.update(visible=True), liste, bouton, choix_possibles


def _noeud_du_libelle(libelle):
    return next((n for n, l, _ in ETAPES_BARRE if l == libelle), None)


def _programmer(resultat, libelle):
    """Arret apres l'etape libelle (None = l'etape en cours)."""
    run = _run_actif
    choix_possibles = _etapes_ou_arreter(resultat)
    en_cours = choix_possibles[0] if choix_possibles else None
    if libelle not in choix_possibles:  # etape deja finie, encore affichee : arret apres l'etape en cours
        libelle = None
    demander_arret(run.id_run, None if libelle in (None, en_cours) else _noeud_du_libelle(libelle))


def basculer_arret(resultat, choix, choix_affiches):
    """« Programmer l'arret » / « Annuler l'arret ». Sorties : barre, liste, bouton, choix
    affiches, suivi (haut et bas)."""
    run = _run_actif
    if not (run_en_cours() and run.id_run):
        return (*controle_arret(resultat, choix, choix_affiches), gr.update(), gr.update())
    if arret_demande(run.id_run):
        annuler_arret(run.id_run)
    else:
        _programmer(resultat, choix)
    return (*controle_arret(resultat, choix, choix_affiches), *vue_suivi(resultat))


def changer_etape_arret(resultat, choix, choix_affiches):
    """Autre etape choisie dans la liste alors qu'un arret est programme : il se deplace."""
    run = _run_actif
    if run_en_cours() and run.id_run and arret_demande(run.id_run) and choix:
        _programmer(resultat, choix)
        return (*controle_arret(resultat, choix, choix_affiches), *vue_suivi(resultat))
    return (*controle_arret(resultat, choix, choix_affiches), gr.update(), gr.update())


def point_d_arret(valeur, resultat, choix, choix_affiches):
    """Clic sur une etape de la barre : arret juste apres elle ; un nouveau clic sur la
    meme etape retire l'arret."""
    run = _run_actif
    noeud = (valeur or "").split("|")[0]
    libelle = _libelle_barre(noeud)
    if not (run_en_cours() and run.id_run) or libelle not in _etapes_ou_arreter(resultat):
        return (*controle_arret(resultat, choix, choix_affiches), gr.update(), gr.update())
    if arret_demande(run.id_run) and _apres_quelle_etape(dict(_etat_pour_le_suivi(resultat) or {},
                                                              id_run=run.id_run, _en_cours="oui")) == noeud:
        annuler_arret(run.id_run)
    else:
        _programmer(resultat, libelle)
    return (*controle_arret(resultat, choix, choix_affiches, valeur_voulue=libelle), *vue_suivi(resultat))


def reprise_pour(resultat):
    """« Run en cours » : bouton « Reprendre a ... » pour un run arrete (a la demande,
    plantage, probleme machine), si output/ est toujours le sien. Sorties : ligne,
    bouton, confirmation."""
    cache = gr.update(visible=False)
    id_run = (resultat or {}).get("id_run")
    if (run_en_cours() or not id_run or resultat.get("_en_cours") or _en_attente(resultat) or run_archive(resultat)
            or statut_du_run(resultat) == "A DECIDER"):
        return cache, gr.update(), cache
    choix = choix_de_relance(id_run)
    if not choix or not choix[0].startswith(REPRISE):
        return cache, gr.update(), cache
    return gr.update(visible=True), gr.update(value=f"▶ Reprendre à « {_etape_du_choix(choix[0])} »"), cache


def reprendre_depuis_le_suivi(resultat, sections_choisies):
    """« Confirmer la reprise » dans « Run en cours » : comme Relancer « La ou il s'est
    arrete » dans « Runs existants »."""
    id_run = (resultat or {}).get("id_run", "")
    choix = choix_de_relance(id_run)
    yield from relancer_pipeline(id_run, choix[0] if choix else "", sections_choisies)


# --- Relance annoncee et confirmee ---
# Etapes qui appellent un agent IA (Claude) ; les autres sont des controles sans IA
ETAPES_IA = ("Product Owner", "Architect", "Test Agent", "Developer", "Frontend", "Dockerization", "Agent E2E")


def _etapes_refaites(choix) -> list[str]:
    etapes = list(ETAPES_REJOUABLES)
    return etapes[etapes.index(choix):] if choix in etapes else []


MAX_FICHIERS_ANNONCES = 8  # au-dela, « … » : la liste complete est dans le journal


def _code_avant_relance(id_run, choix) -> str:
    try:
        sauvegarde = point_de_rejeu(id_run, ETAPES_REJOUABLES[choix])
    except RepriseImpossible as e:
        return f"Relance impossible : {e}"
    version = version_du_checkpoint(id_run, sauvegarde.config["configurable"].get("checkpoint_id"))
    if version:
        texte = (f"Le code de output/ est d'abord remis tel qu'avant « {choix} » (version n° {version['n']}) ; "
                 "le code actuel est gardé comme version.")
        modifies = modifies_a_la_main(sauvegarde.values.get("dossier_docker", "output"), id_run)
        if modifies:
            noms = ", ".join(modifies[:MAX_FICHIERS_ANNONCES]) + (" …" if len(modifies) > MAX_FICHIERS_ANNONCES else "")
            texte += (f" ⚠ {len(modifies)} fichier(s) modifié(s) depuis la fin de la dernière étape (à la main ?) "
                      f"seront remplacés : {noms}. Pour les retrouver après la relance : « Versions du code », "
                      "version « avant le rejeu ».")
        return texte
    if choix == "Product Owner":
        return "Le code actuel de output/ est gardé : les agents le réécrivent."
    return ("Aucune version du code n'est enregistrée avant cette étape (run lancé avant cette mise à jour) : "
            "le code actuel de output/ est gardé, et les agents écrivent par-dessus.")


def annonce_relance(id_run, choix) -> str:
    """Sous « Relancer a partir de » : ce qui sera refait (et paye), ce qui est garde,
    et ce que devient le code. En rouge si tout le run est refait."""
    id_run = (id_run or "").strip()
    if not id_run or not choix or _est_le_run_qui_tourne(id_run):
        return ""
    resultat = etat_du_run(id_run)
    if not resultat or run_archive(resultat) or statut_du_run(resultat) in ("A APPROUVER", "A DECIDER"):
        return ""
    if choix.startswith(REPRISE):
        titre, lignes, puces = "Reprise : rien n'est refait.", [
            f"Le run continue à « {_etape_du_choix(choix)} ».",
            "Les étapes déjà faites et le code de output/ sont gardés tels quels."], []
        fond, bord, couleur = "#F0FDF4", "#86EFAC", "#14532D"
    else:
        refaites = _etapes_refaites(choix)
        if not refaites:
            return ""
        gardees = list(ETAPES_REJOUABLES)[:len(ETAPES_REJOUABLES) - len(refaites)]
        n_ia = sum(1 for e in refaites if e in ETAPES_IA)
        lignes = [f"{len(refaites)} étape(s) refaite(s), dont {n_ia} appel(s) aux agents IA (Claude), "
                  "sans compter les corrections éventuelles.",
                  (f"Gardées, ni refaites ni repayées : {', '.join(gardees)}." if gardees
                   else "Aucune étape n'est gardée : c'est un run complet, comme un nouveau projet."),
                  _code_avant_relance(id_run, choix)]
        puces = [_puce(e, *(("#FED7AA", "#7C2D12") if e in ETAPES_IA else ("#FFFFFF", "#4B5563")), 12)
                 for e in refaites]
        if gardees:
            titre, fond, bord, couleur = "Ce qui va être refait :", "#FFF7ED", "#FDBA74", "#7C2D12"
        else:
            titre, fond, bord, couleur = "⚠ Tout le run est refait.", "#FEF2F2", "#F87171", "#7F1D1D"
    liste = "".join(f"<li>{_e(l)}</li>" for l in lignes)
    bloc_puces = (f'<div style="display:flex;flex-wrap:wrap;gap:4px;margin:6px 0">{" ".join(puces)}</div>'
                  '<div style="font-size:12.5px">En orange : les étapes qui appellent un agent IA.</div>'
                  if puces else "")
    return (f'<div style="border:1.5px solid {bord};background:{fond};color:{couleur};border-radius:10px;'
            f'padding:10px 14px;font-size:14px;line-height:1.5"><strong>{_e(titre)}</strong>{bloc_puces}'
            f'<ul style="margin:4px 0 0 18px;padding:0">{liste}</ul></div>')


def preparer_relance(id_run, choix):
    """Premier clic sur « Relancer » : rien ne part, la confirmation s'affiche.
    Sorties : ligne de confirmation, bouton « Confirmer »."""
    if not (id_run or "").strip() or not choix:
        return gr.update(visible=False), gr.update()
    if choix.startswith(REPRISE):
        return gr.update(visible=True), gr.update(value="Confirmer la reprise", variant="primary")
    n = len(_etapes_refaites(choix))
    return (gr.update(visible=True),
            gr.update(value=f"Confirmer : refaire {n} étape(s)", variant="stop" if choix == "Product Owner" else "primary"))


def desarmer_relance():
    """Annuler, ou changement d'etape ou de run : la confirmation disparait."""
    return gr.update(visible=False)


def info_remettre() -> str:
    return ("Crée un nouveau run depuis le début, avec le même formulaire : toutes les étapes sont refaites. "
            "Pour garder les étapes déjà faites, utilise plutôt « Relancer à partir de : La ou il s'est arrete » "
            "dans « Runs existants ».")


# --- Versions du code ---

def _libelle_version(v) -> str:
    nom = v.get("libelle") if str(v.get("etape", "")).startswith("avant_") else f"après {_libelle_etape(v.get('etape'))}"
    return f"n° {v['n']} · {nom} · {str(v.get('heure', ''))[11:16]} · {resume_version(v)}"


def versions_pour(texte_id):
    """« Runs existants » : les versions du code du run choisi (cachees si le run est
    archive ou si un run tourne). Sorties : bloc, liste, confirmation, message."""
    id_run = (texte_id or "").strip()
    versions = versions_du_code(id_run) if id_run else []
    resultat = etat_du_run(id_run) if versions else {}
    visible = bool(versions) and not run_archive(resultat) and not run_en_cours()
    choix = [_libelle_version(v) for v in versions]
    return (gr.update(visible=visible), gr.update(choices=choix, value=choix[0] if choix else None),
            gr.update(visible=False), "")


def _version_choisie(texte_id, choix):
    numero = re.match(r"n° (\d+)", choix or "")
    versions = versions_du_code((texte_id or "").strip()) if numero else []
    return next((v for v in versions if v["n"] == int(numero.group(1))), None), versions


def changements_version(texte_id, choix):
    """« Voir ce qui a changé » : le git diff entre la version choisie et la précédente."""
    id_run = (texte_id or "").strip()
    version, versions = _version_choisie(id_run, choix)
    if not version:
        return ""
    if not version.get("git"):
        return _encadre("Pas d'historique git pour cette version.",
                        "Elle date d'avant l'ajout de git, ou git n'est pas installé dans l'image AutoDev.",
                        "#F9FAFB", "#E5E7EB", "#374151")
    avant = next((v.get("git") for v in versions if v["n"] < version["n"] and v.get("git")), None)
    texte = historique_git.changements(id_run, version["git"], avant)
    if not texte.strip():
        return _encadre("Aucun changement.", "Cette étape n'a modifié aucun fichier.", "#F9FAFB", "#E5E7EB", "#374151")
    lignes = []
    for ligne in texte.splitlines():
        style = ("background:#F0FDF4;color:#15603A" if ligne.startswith("+") and not ligne.startswith("+++")
                 else "background:#FEF2F2;color:#991B1B" if ligne.startswith("-") and not ligne.startswith("---")
                 else "color:#6B7280;font-weight:600" if ligne.startswith(("diff --git", "@@")) else "")
        lignes.append(f'<div style="{style}">{_e(ligne) or "&nbsp;"}</div>')
    return ('<div style="font-family:ui-monospace,Consolas,monospace;font-size:12.5px;line-height:1.45;'
            'border:1px solid #E5E7EB;border-radius:8px;padding:8px 10px;max-height:520px;overflow:auto;'
            f'white-space:pre-wrap;background:#FFFFFF">{"".join(lignes)}</div>')


def archive_historique(texte_id):
    """« Télécharger avec l'historique git » : un zip du code avec son dossier .git."""
    id_run = (texte_id or "").strip()
    chemin = historique_git.archive(id_run, tempfile.mkdtemp()) if id_run else None
    if not chemin:
        return gr.update(visible=False), _encadre(
            "Pas d'historique git pour ce run.", "Seuls les runs lancés après l'ajout de git en ont un.",
            "#F9FAFB", "#E5E7EB", "#374151")
    return gr.update(value=chemin, visible=True), ""


def preparer_restauration(choix):
    """« Restaurer cette version » : demande confirmation. Sorties : confirmation, texte."""
    if not choix:
        return gr.update(visible=False), ""
    numero, nom = choix.split(" · ")[:2]
    return (gr.update(visible=True),
            f"**Restaurer la version {numero} ({nom}) ?** Les fichiers de output/ redeviennent ceux de cette "
            "version. Le code actuel est d'abord gardé comme nouvelle version : tu peux revenir en arrière. "
            "Le fichier .env n'est jamais touché, aucun agent n'est relancé, le statut du run ne change pas.")


def confirmer_restauration(texte_id, choix):
    """Remet output/ a la version choisie. Sorties : liste, confirmation, message."""
    id_run = (texte_id or "").strip()
    numero = re.match(r"n° (\d+)", choix or "")
    if run_en_cours():
        message = _encadre("Restauration refusée.", "Un run tourne : il écrit dans output/. Attends sa fin.",
                           "#FFFBEB", "#FCD34D", "#78350F")
        return gr.update(), gr.update(visible=False), message
    if not id_run or not numero:
        return gr.update(), gr.update(visible=False), ""
    try:
        resultat = restaurer_version(id_run, int(numero.group(1)))
    except (RepriseImpossible, ValueError) as e:
        return gr.update(), gr.update(visible=False), _encadre("Restauration impossible.", str(e),
                                                              "#FEF2F2", "#FCA5A5", "#7F1D1D")
    message = _encadre("✓ Code restauré.",
                       f"output/ est revenu à la version {choix.split(' · ')[0]} ({resultat['reecrits']} fichier(s) "
                       f"réécrit(s), {resultat['effaces']} effacé(s)). Le code d'avant est gardé en "
                       f"n° {resultat['gardee']}.", "#ECFDF5", "#6EE7B7", "#065F46")
    choix_maj = [_libelle_version(v) for v in versions_du_code(id_run)]
    return gr.update(choices=choix_maj, value=choix_maj[0] if choix_maj else None), gr.update(visible=False), message


def panneau_pour(texte_id) -> str:
    """Panneau « que faire » du run choisi, recalcule depuis son dernier etat sauvegarde."""
    id_run = (texte_id or "").strip()
    if not id_run:
        return ""
    resultat = etat_du_run(id_run)
    if _est_le_run_qui_tourne(id_run):
        resultat = dict(resultat, _en_cours="en_cours")
    return panneau_du_run(id_run, resultat)


# --- « Demander une modification » (Runs existants) ---

def modification_pour(texte_id):
    """Bouton « ✎ Demander une modification » : seulement pour un run fini qui a du code.
    Sorties : bouton, bloc de saisie (ferme), message."""
    id_run = (texte_id or "").strip()
    resultat = etat_du_run(id_run) if id_run else {}
    possible = bool(resultat.get("user_stories") and lire_versions(id_run)
                    and not _est_le_run_qui_tourne(id_run) and not _en_attente(resultat)
                    and not resultat.get("demande_a_preciser"))
    return gr.update(visible=possible), gr.update(visible=False), ""


def ouvrir_modification():
    return gr.update(visible=True), gr.update(value=""), ""


def fermer_modification():
    return gr.update(visible=False), ""


def demander_modification(texte_id, demande):
    """« Envoyer au Product Owner » : un nouveau run « <projet> · modification N » entre dans la
    file ; il repart du code de ce run, qui reste intact. Sorties : bloc de saisie, message."""
    id_run = (texte_id or "").strip()
    demande = (demande or "").strip()
    if len(demande) < 10:
        return gr.update(visible=True), alerte_depuis_texte("⚠️ Écris ce qui doit changer (une phrase au moins).")
    besoin = etat_du_run(id_run).get("besoin") if id_run else None
    if besoin is None:
        return gr.update(visible=True), alerte_depuis_texte("⚠️ Choisis d'abord un run dans la liste.")
    numero = modif.numero_suivant(id_run, historique_runs(limite=200))
    besoin_modif = modif.besoin_de_modification(besoin, id_run, demande, numero)
    try:
        element = FILE.ajouter(besoin_modif)
    except ProjetDejaDansLaFile as e:
        return gr.update(visible=True), alerte_depuis_texte(f"⚠️ {e}")
    message = (f"✔ « {titre_affiche(besoin_modif)} » ajoutée à la file (n° {element.numero}). Le Product Owner "
               "prépare les changements des user stories ; tu les approuveras dans « Run en cours », avant que "
               "le code soit touché. Le run d'origine reste intact.")
    if FILE.en_pause:
        message += " La file est en pause : voir « Run en cours »."
    return gr.update(visible=False), (f'<div style="border:1px solid #A7F3D0;background:#ECFDF5;color:#065F46;'
                                      f'border-radius:10px;padding:10px 14px;font-size:14px">{_e(message)}</div>')


def actions_du_run_choisi(texte_id, choix, avec_desarmer=False):
    """Apres un choix de run ou la fin d'un run : annonce, versions, panneau et bouton
    « Relire » a jour, meme si le run choisi n'a pas change (ex : approuve, puis arrete)."""
    debut = (annonce_relance(texte_id, choix),) + ((desarmer_relance(),) if avec_desarmer else ())
    return (*debut, *versions_pour(texte_id), panneau_pour(texte_id), approbation_pour(texte_id))


def vue_suivi(resultat):
    """« Run en cours » : le haut (jusqu'a la carte Product Owner) et le bas (les autres
    cartes) ; les questions du Product Owner s'affichent entre les deux."""
    etat = _etat_pour_le_suivi(resultat)
    return vue_run(etat, avec_chrono=True, partie="haut"), vue_run(etat, partie="bas")


def rafraichir_suivi(resultat, choix=None, choix_affiches=None):
    """Toutes les 5 s : le chronometre, le point orange de l'onglet et la barre d'arret."""
    controle = controle_arret(resultat, choix, choix_affiches)
    if run_en_cours():
        haut, bas = vue_suivi(resultat)
        return haut, gr.update(label="Run en cours ●"), *controle, bas
    return gr.update(), gr.update(label="Run en cours"), *controle, gr.update()


def apres_changement_du_run(resultat, filtre="Tous", recherche=""):
    """Fin ou progression du run suivi : l'historique est remis a jour. A la
    fin du run, il devient le run choisi dans « Runs existants ».
    Sorties : tableau, ids, liste et bouton Relancer, texte de l'ID, vue choisie."""
    lignes, ids = runs_pour_tableau(filtre, recherche)
    if resultat and not resultat.get("_en_cours") and not run_en_cours():
        id_fini = resultat.get("id_run")
        return (tableau_runs(lignes), ids, *relance_pour(id_fini, resultat), texte_id(id_fini), vue_run(resultat))
    return (tableau_runs(lignes), ids) + (gr.update(),) * 4


# Lancer, Reprendre et Rejouer affichent l'onglet « Run en cours » : un petit
# script cote navigateur clique sur l'onglet, puis transmet les valeurs du
# formulaire a la fonction Python sans les modifier.
JS_ALLER_AU_RUN_EN_COURS = """(...valeurs) => {
    const onglet = [...document.querySelectorAll('button[role=tab]')]
        .find(b => b.innerText.trim().startsWith('Run en cours'));
    if (onglet) onglet.click();
    return valeurs;
}"""


with gr.Blocks(title="AutoDev — Generateur de backend et frontend automatique") as demo:
    gr.Markdown(
        "# AutoDev — Generateur de backend et frontend automatique\n"
        "Decris ton projet dans « Nouveau projet », suis-le dans « Run en cours », "
        "relance un run dans « Runs existants »."
    )

    with gr.Tabs(selected="nouveau") as onglets:
        with gr.Tab("Nouveau projet", id="nouveau"):
            titre = gr.Textbox(label="Titre du projet", placeholder="Ex: Todo App 1")
            description = gr.Textbox(label="Description", lines=3, placeholder="Decris ton projet en quelques phrases")
            utilisateurs = gr.Textbox(label="Utilisateurs cibles", placeholder="Ex: Etudiants, particuliers...")
            fonctionnalites = gr.Textbox(label="Fonctionnalites cles (separees par virgules)", placeholder="login, creer tache, marquer terminee")
            structure = gr.Textbox(label="Organisation de l'interface", lines=2, placeholder="Ex: pages/sections souhaitees, organisation generale (optionnel)")
            with gr.Row():
                bouton_lancer = gr.Button("Lancer le pipeline", variant="primary")
                bouton_ajouter_file = gr.Button("Ajouter a la file d'attente")
            message_file = gr.HTML()
            # Analyse de la demande par le Product Owner : scenarios ou questions
            panneau_analyse = gr.HTML()
            with gr.Row():
                boutons_scenario = [gr.Button(visible=False, size="sm") for _ in LETTRES]
            bouton_aucun = gr.Button("Aucun ne me convient", visible=False, size="sm", variant="secondary")

        with gr.Tab("Run en cours", id="en_cours") as onglet_en_cours:
            alerte = gr.HTML()
            # File d'attente : une ligne repliee (etat + nombre de projets par statut), un clic l'ouvre
            with gr.Accordion(resume_file(), open=False, elem_classes="carte") as accordeon_file:
                with gr.Row():
                    bouton_pause_file = gr.Button("⏸ Mettre la file en pause", size="sm", scale=0, min_width=230)
                    bouton_vider_file = gr.Button("Vider la file…", size="sm", scale=0, min_width=150)
                with gr.Row(visible=False) as ligne_confirmer_vider:
                    gr.Markdown("**Vider la file ?** Les projets en attente sont retirés, les terminés effacés de "
                                "la liste. Ils restent tous dans « Runs existants ».")
                    bouton_confirmer_vider = gr.Button("Oui, vider", variant="stop", size="sm", scale=0, min_width=120)
                    bouton_annuler_vider = gr.Button("Annuler", size="sm", scale=0, min_width=120)
                bloc_file = gr.HTML(vue_file())
                action_file_cachee = gr.Textbox(elem_id="action-file", show_label=False, container=False)
                bouton_action_file = gr.Button("action file", elem_id="bouton-action-file")
            # Pendant un run : s'arreter apres une etape (liste, ou clic sur la barre d'etapes)
            with gr.Row(visible=False, elem_classes=["carte", "barre-arret"]) as ligne_arret:
                liste_arret = gr.Dropdown(choices=[], label="S'arrêter après l'étape", scale=3,
                                          allow_custom_value=True,  # valeur d'une etape qui vient de finir
                                          info="Ou clique sur une étape de la barre ci-dessous : un rond rouge ⏸ "
                                               "marque où le run s'arrêtera. Rien de ce qui est fait n'est perdu.")
                bouton_arreter = gr.Button("⏸ Programmer l'arrêt", variant="stop", scale=1)
            choix_arret_affiches = gr.State(None)
            point_arret = gr.Textbox(elem_id="point-arret", show_label=False, container=False)
            # Boutons des remarques de securite : HORS de la barre « File d'attente » (repliee, ses
            # composants ne sont pas dans la page et le clic etait perdu)
            action_remarque_cachee = gr.Textbox(elem_id="action-remarque", show_label=False, container=False)
            bouton_action_remarque = gr.Button("action remarque", elem_id="bouton-action-remarque")
            bouton_point_arret = gr.Button("point d'arret", elem_id="bouton-point-arret")
            # Run arrete : le reprendre ici, sans passer par « Runs existants »
            with gr.Row(visible=False, elem_classes="carte") as ligne_reprise:
                gr.Markdown("**Run arrêté.** Reprendre ne refait rien : il continue à l'étape indiquée.")
                bouton_reprendre_run = gr.Button("▶ Reprendre", variant="primary")
            # Pause « a decider » (remarques de securite de Claude) : valider ici
            with gr.Row(visible=False, elem_classes="carte") as ligne_decision:
                texte_decision = gr.Markdown()
                bouton_valider_decision = gr.Button("Valider mes choix et continuer", variant="primary", scale=0,
                                                    min_width=260)
                bouton_tout_ignorer = gr.Button("Tout ignorer et continuer", scale=0, min_width=220)
            with gr.Row(visible=False) as ligne_confirmer_reprise:
                bouton_confirmer_reprise = gr.Button("▶ Confirmer la reprise", variant="primary")
                bouton_annuler_reprise = gr.Button("Annuler")
            with gr.Column(elem_classes="suivi-run"):
                suivi = gr.HTML(vue_run(None, partie="haut"))
                # Questions du Product Owner : repliees sous sa carte, un bouton les ouvre
                bouton_repondre = gr.Button("Répondre aux questions du Product Owner ▾", variant="primary",
                                            visible=False, elem_classes="sous-po")
                with gr.Column(visible=False, elem_classes=["carte", "sous-po", "questions-po"]) as bloc_questions:
                    texte_questions = gr.Markdown()
                    choix_questions = [gr.Radio(choices=[], visible=False) for _ in range(MAX_QUESTIONS)]
                    # Revue des user stories : confirmees par defaut ; refuser, modifier, ajouter
                    gr.Markdown("**User stories** · toutes sont confirmées par défaut. Refuse, modifie ou "
                                "ajoute seulement ce qui doit changer.")
                    liste_revue = gr.HTML()
                    action_us_cachee = gr.Textbox(elem_id="action-us", show_label=False, container=False)
                    bouton_action_us = gr.Button("action us", elem_id="bouton-action-us")
                    with gr.Column(visible=False, elem_classes="carte") as editeur_us:
                        titre_edition = gr.Markdown()
                        edition_description = gr.Textbox(label="Description", lines=2)
                        edition_criteres = gr.Textbox(label="Critères d'acceptation (un par ligne)", lines=4)
                        message_edition = gr.Markdown()
                        with gr.Row():
                            bouton_enregistrer_us = gr.Button("Enregistrer la modification", scale=2)
                            bouton_annuler_us = gr.Button("Annuler", scale=1)
                    with gr.Accordion("➕ Ajouter une user story", open=False):
                        ajout_titre = gr.Textbox(label="Titre", placeholder="Archiver une expérience terminée")
                        ajout_description = gr.Textbox(
                            label="En tant que… je veux… afin de…", lines=2,
                            placeholder="En tant que chef de projet, je veux archiver une expérience terminée "
                                        "afin de désencombrer les listes")
                        ajout_criteres = gr.Textbox(label="Critères d'acceptation (un par ligne)", lines=3)
                        ajout_po = gr.Checkbox(value=True, label="Laisser le Product Owner écrire les critères "
                                                                "(le run s'arrête ensuite pour une dernière relecture)")
                        bouton_ajout_us = gr.Button("Ajouter")
                        message_ajout = gr.Markdown()
                    resume_revue = gr.Markdown()
                    decisions_us = gr.State(None)
                    us_en_edition = gr.State("")
                    with gr.Row():
                        bouton_valider_reponses = gr.Button("Valider mes réponses et continuer", variant="primary",
                                                            scale=3)
                        bouton_replier = gr.Button("Replier", scale=1)
                suivi_bas = gr.HTML("")
            with gr.Accordion("Rapport detaille (texte brut)", open=False):
                resultat_texte = gr.Textbox(show_label=False, lines=22)

        with gr.Tab("Runs existants", id="runs"):
            gr.Markdown("Choisis un run dans la liste : ce que tu peux en faire s'affiche à droite.")
            with gr.Row(equal_height=False):
                with gr.Column(scale=11, elem_classes="carte"):
                    with gr.Row(equal_height=True):
                        recherche_runs = gr.Textbox(label="Rechercher un projet", placeholder="ex : Stock du labo",
                                                    scale=3)
                        bouton_actualiser = gr.Button("Actualiser la liste", size="sm", scale=1)
                    filtre_runs = gr.Radio(choices=list(FILTRES_RUNS), value="Tous", label="Filtrer par résultat")
                    table_runs = gr.Dataframe(
                        headers=COLONNES_HISTORIQUE, datatype=["str", "str", "html", "str"],
                        interactive=False, wrap=True, elem_classes="table-runs",
                        column_widths=["30%", "20%", "26%", "24%"],
                        label="Clique sur une ligne pour choisir le run",
                    )
                with gr.Column(scale=9):
                    with gr.Column(elem_classes="carte"):
                        id_affiche = gr.Textbox(label="ID du run choisi", interactive=False, buttons=["copy"],
                                                placeholder="Aucun run choisi")
                        panneau_run = gr.HTML()
                        bouton_relire = gr.Button("Relire dans « Run en cours »", variant="primary",
                                                  visible=False)
                        etape_relance = gr.Dropdown(
                            choices=list(ETAPES_REJOUABLES), value=list(ETAPES_REJOUABLES)[0],
                            label="Relancer à partir de (les étapes d'avant ne sont ni refaites ni repayées)",
                        )
                        annonce = gr.HTML()
                        bouton_relancer = gr.Button(TEXTE_AUCUN_RUN_CHOISI, variant="primary", interactive=False)
                        with gr.Row(visible=False) as ligne_confirmer_relance:
                            bouton_confirmer_relance = gr.Button("Confirmer", variant="primary")
                            bouton_annuler_relance = gr.Button("Annuler")
                        bouton_nouveau_projet = gr.Button("Relancer comme nouveau projet (formulaire prérempli)",
                                                          visible=False)
                        bouton_modifier = gr.Button("✎ Demander une modification", visible=False)
                        with gr.Column(visible=False) as bloc_modification:
                            texte_modification = gr.Textbox(
                                label="Qu'est-ce qui doit changer ?", lines=3,
                                placeholder="Ex : ajouter l'export PDF de la comparaison des expériences, et "
                                            "permettre au chef de projet d'archiver une expérience terminée.")
                            gr.Markdown("Une fonctionnalité oubliée, une règle à changer, un écran à revoir… Le "
                                        "Product Owner compare avec les user stories actuelles et te montre ce qui "
                                        "change, **avant que le code soit touché**. Le run d'origine reste intact : "
                                        "un nouveau run « … · modification N » repart de son code.")
                            with gr.Accordion("Ce qui sera refait (en orange : appel à l'IA)", open=False):
                                gr.HTML(_html_changements([]))
                            with gr.Row():
                                bouton_envoyer_modification = gr.Button("Envoyer au Product Owner", variant="primary")
                                bouton_annuler_modification = gr.Button("Annuler")
                        message_modification = gr.HTML()
                    with gr.Accordion("Versions du code", open=False, visible=False,
                                      elem_classes="carte") as bloc_versions:
                        gr.Markdown("Une version de output/ est enregistrée après chaque étape. Restaurer remet "
                                    "seulement les fichiers ; aucun agent n'est relancé.")
                        liste_versions = gr.Dropdown(choices=[], label="Version (la plus récente en premier)")
                        with gr.Row():
                            bouton_restaurer = gr.Button("Restaurer cette version", size="sm")
                            bouton_changements = gr.Button("Voir ce qui a changé (git)", size="sm")
                            bouton_preparer_git = gr.Button("Télécharger avec l'historique git", size="sm")
                        telecharger_git = gr.DownloadButton("⬇ Zip du code avec son historique git", visible=False,
                                                            size="sm")
                        vue_changements = gr.HTML()
                        with gr.Column(visible=False) as confirmation_restauration:
                            texte_restauration = gr.Markdown()
                            with gr.Row():
                                bouton_confirmer_restauration = gr.Button("Confirmer la restauration",
                                                                          variant="primary", size="sm")
                                bouton_annuler_restauration = gr.Button("Annuler", size="sm")
                        message_versions = gr.HTML()
                    with gr.Column(elem_classes="carte"):
                        gr.Markdown("**Télécharger** · Documents")
                        with gr.Row():
                            boutons_fichiers = [
                                gr.DownloadButton(texte, visible=False, size="sm")
                                for texte in ("User stories", "Architecture")
                            ]
                            bouton_plan = gr.DownloadButton("Plan de test", visible=False, size="sm")
                        gr.Markdown("Code et preuves")
                        with gr.Row():
                            boutons_fichiers += [
                                gr.DownloadButton(texte, visible=False, size="sm")
                                for texte in ("Code généré (zip, sans .env)", "Captures et vidéos E2E (zip)")
                            ]
            vue_choisie = gr.HTML(VUE_CHOISIR_UN_RUN)
            galerie_captures = gr.Gallery(
                label="Captures et vidéos E2E : clique pour agrandir, flèches pour passer à la suivante",
                columns=4, height="auto", object_fit="contain", visible=False,
            )

    # Composants caches, utilises par les fonctions du pipeline
    liens = gr.HTML(visible=False)  # les liens sont affiches sous le run choisi
    id_run = gr.Textbox(visible=False)
    ids_runs = gr.State([])
    sections_choisies = gr.CheckboxGroup(choices=TOUTES_LES_SECTIONS, value=TOUTES_LES_SECTIONS, visible=False)
    user_stories_json = gr.Code(language="json", visible=False)
    resultat_state = gr.State(None)
    sorties_run = [resultat_texte, user_stories_json, resultat_state, bouton_lancer, bouton_relancer, id_run]
    analyse_state = gr.State(None)     # derniere analyse non claire (pour les boutons de scenario)
    besoin_pret = gr.State(None)       # demande acceptee par l'analyse, a lancer ou a mettre en file
    scenario_rempli = gr.State(None)   # scenario choisi : champs remplis et trace pour le rapport
    champs_formulaire = [titre, description, utilisateurs, fonctionnalites, structure]
    sorties_analyse = [panneau_analyse, analyse_state, besoin_pret, scenario_rempli, onglets,
                       *boutons_scenario, bouton_aucun]

    # concurrency_limit=None : ces fonctions ne font que suivre un run qui tourne
    # dans son propre thread ; un suivi abandonne (page deconnectee) ne doit pas
    # bloquer les suivants. _demarrer_run empeche deux runs en parallele.
    # « Lancer » : le Product Owner analyse d'abord la demande ; le run ne part (et l'onglet
    # « Run en cours » ne s'ouvre) que si elle est claire ou si un scenario a ete choisi
    bouton_lancer.click(
        fn=preparer_lancement, inputs=[*champs_formulaire, scenario_rempli], outputs=sorties_analyse,
    ).then(
        fn=lancer_si_pret, inputs=[besoin_pret, sections_choisies], outputs=sorties_run,
        concurrency_limit=None,
    )
    for numero, bouton in enumerate(boutons_scenario):
        bouton.click(fn=functools.partial(choisir_scenario, numero), inputs=analyse_state,
                     outputs=[*champs_formulaire[:4], scenario_rempli, panneau_analyse,
                              *boutons_scenario, bouton_aucun])
    bouton_aucun.click(fn=aucun_scenario, inputs=analyse_state,
                       outputs=[panneau_analyse, scenario_rempli, *boutons_scenario, bouton_aucun])
    # « Relancer » ne part qu'apres confirmation : le premier clic
    # affiche « Confirmer / Annuler » sous l'annonce de ce qui sera refait
    bouton_relancer.click(fn=preparer_relance, inputs=[id_run, etape_relance],
                          outputs=[ligne_confirmer_relance, bouton_confirmer_relance])
    bouton_confirmer_relance.click(
        fn=relancer_pipeline,
        js=JS_ALLER_AU_RUN_EN_COURS,  # ouvre l'onglet « Run en cours »
        inputs=[id_run, etape_relance, sections_choisies],
        outputs=sorties_run,
        concurrency_limit=None,
    )
    bouton_confirmer_relance.click(fn=desarmer_relance, outputs=ligne_confirmer_relance)
    bouton_annuler_relance.click(fn=desarmer_relance, outputs=ligne_confirmer_relance)
    demo.load(
        fn=suivre_run_actif,
        inputs=[sections_choisies],
        outputs=sorties_run,
        concurrency_limit=None,
    )
    demo.load(fn=charger_page, outputs=[table_runs, ids_runs, id_run, id_affiche, resultat_state,
                                        vue_choisie, liens, bouton_plan, etape_relance, bouton_relancer,
                                        *boutons_fichiers, panneau_run, bouton_nouveau_projet, galerie_captures])
    # Le suivi (onglet « Run en cours ») et l'historique suivent le run
    resultat_state.change(fn=vue_suivi, inputs=resultat_state, outputs=[suivi, suivi_bas])
    resultat_state.change(fn=apres_changement_du_run, inputs=[resultat_state, filtre_runs, recherche_runs],
                          outputs=[table_runs, ids_runs, etape_relance, bouton_relancer, id_affiche, vue_choisie]
                          ).then(fn=actions_du_run_choisi, inputs=[id_affiche, etape_relance],
                                 outputs=[annonce, bloc_versions, liste_versions, confirmation_restauration, message_versions,
                                          panneau_run, bouton_relire])
    resultat_texte.change(fn=alerte_depuis_texte, inputs=resultat_texte, outputs=alerte)
    minuteur = gr.Timer(5)
    entrees_arret = [resultat_state, liste_arret, choix_arret_affiches]
    minuteur.tick(fn=rafraichir_suivi, inputs=entrees_arret,
                  outputs=[suivi, onglet_en_cours, *[ligne_arret, liste_arret, bouton_arreter, choix_arret_affiches], suivi_bas])
    bouton_arreter.click(fn=basculer_arret, inputs=entrees_arret, outputs=[*[ligne_arret, liste_arret, bouton_arreter, choix_arret_affiches], suivi, suivi_bas])
    liste_arret.input(fn=changer_etape_arret, inputs=entrees_arret, outputs=[*[ligne_arret, liste_arret, bouton_arreter, choix_arret_affiches], suivi, suivi_bas])
    bouton_point_arret.click(fn=point_d_arret, inputs=[point_arret, resultat_state, liste_arret, choix_arret_affiches],
                             js="(point, ...reste) => [window.__autodevPoint || '', ...reste]",
                             outputs=[*[ligne_arret, liste_arret, bouton_arreter, choix_arret_affiches], suivi, suivi_bas])
    resultat_state.change(fn=controle_arret, inputs=entrees_arret, outputs=[ligne_arret, liste_arret, bouton_arreter, choix_arret_affiches])  # cache des la fin du run
    # Reprendre un run arrete, depuis « Run en cours »
    resultat_state.change(fn=reprise_pour, inputs=resultat_state,
                          outputs=[ligne_reprise, bouton_reprendre_run, ligne_confirmer_reprise])
    bouton_reprendre_run.click(fn=lambda: gr.update(visible=True), outputs=ligne_confirmer_reprise)
    bouton_annuler_reprise.click(fn=lambda: gr.update(visible=False), outputs=ligne_confirmer_reprise)
    bouton_confirmer_reprise.click(fn=lambda: (gr.update(visible=False), gr.update(visible=False)),
                                   outputs=[ligne_confirmer_reprise, ligne_reprise])
    bouton_confirmer_reprise.click(fn=reprendre_depuis_le_suivi, inputs=[resultat_state, sections_choisies],
                                   outputs=sorties_run, concurrency_limit=None)
    sorties_file = [accordeon_file, bloc_file, bouton_pause_file, bouton_vider_file]
    minuteur.tick(fn=rafraichir_file, outputs=sorties_file)
    minuteur.tick(fn=suivre_approbation, inputs=resultat_state, outputs=resultat_state)

    # File d'attente
    bouton_ajouter_file.click(
        fn=preparer_ajout_file, inputs=[*champs_formulaire, scenario_rempli], outputs=sorties_analyse,
    ).then(fn=ajouter_si_pret, inputs=[besoin_pret], outputs=[message_file, bloc_file]
    ).then(fn=controles_file, outputs=sorties_file)
    bouton_pause_file.click(fn=basculer_pause_file, outputs=sorties_file)
    bouton_vider_file.click(fn=lambda: gr.update(visible=True), outputs=ligne_confirmer_vider)
    bouton_annuler_vider.click(fn=lambda: gr.update(visible=False), outputs=ligne_confirmer_vider)
    bouton_confirmer_vider.click(fn=lambda: (*vider_la_file(), gr.update(visible=False)),
                                 outputs=[*sorties_file, ligne_confirmer_vider])
    bouton_action_file.click(fn=action_file, inputs=action_file_cachee,
                             js="(valeur) => window.__autodevActionFile || ''", outputs=sorties_file)
    bouton_action_remarque.click(fn=lambda v: v, inputs=action_remarque_cachee, outputs=action_remarque_cachee,
                                 js="(valeur) => window.__autodevActionRemarque || ''"
                                 ).then(fn=action_remarque, inputs=[action_remarque_cachee, resultat_state, id_run],
                                        outputs=[resultat_state, vue_choisie])
    # Onglet « Runs existants »
    table_runs.select(
        fn=choisir_run, inputs=[ids_runs],
        outputs=[id_run, id_affiche, vue_choisie, liens, bouton_plan, etape_relance, bouton_relancer,
                 *boutons_fichiers, panneau_run, bouton_nouveau_projet, galerie_captures],
    ).then(  # meme run choisi de nouveau (ex : apres une relance) : annonce et versions a jour
        fn=functools.partial(actions_du_run_choisi, avec_desarmer=True), inputs=[id_run, etape_relance],
        outputs=[annonce, ligne_confirmer_relance, bloc_versions, liste_versions, confirmation_restauration,
                 message_versions, panneau_run, bouton_relire]
    ).then(fn=modification_pour, inputs=id_run, outputs=[bouton_modifier, bloc_modification, message_modification])
    bouton_modifier.click(fn=ouvrir_modification, outputs=[bloc_modification, texte_modification, message_modification])
    bouton_annuler_modification.click(fn=fermer_modification, outputs=[bloc_modification, message_modification])
    bouton_envoyer_modification.click(fn=demander_modification, inputs=[id_run, texte_modification],
                                      outputs=[bloc_modification, message_modification])
    bouton_actualiser.click(fn=actualiser_runs, inputs=[filtre_runs, recherche_runs], outputs=[table_runs, ids_runs])
    filtre_runs.change(fn=actualiser_runs, inputs=[filtre_runs, recherche_runs], outputs=[table_runs, ids_runs])
    recherche_runs.change(fn=actualiser_runs, inputs=[filtre_runs, recherche_runs], outputs=[table_runs, ids_runs])
    bouton_nouveau_projet.click(fn=preremplir_depuis_run, inputs=[id_run],
                                outputs=[*champs_formulaire, onglets])
    etape_relance.change(fn=libelle_relancer, inputs=etape_relance, outputs=bouton_relancer)
    etape_relance.change(fn=annonce_relance, inputs=[id_run, etape_relance], outputs=annonce)
    etape_relance.change(fn=desarmer_relance, outputs=ligne_confirmer_relance)
    id_affiche.change(fn=annonce_relance, inputs=[id_run, etape_relance], outputs=annonce)
    id_affiche.change(fn=desarmer_relance, outputs=ligne_confirmer_relance)
    # Versions du code
    id_affiche.change(fn=versions_pour, inputs=id_affiche,
                      outputs=[bloc_versions, liste_versions, confirmation_restauration, message_versions])
    bouton_restaurer.click(fn=preparer_restauration, inputs=liste_versions,
                           outputs=[confirmation_restauration, texte_restauration])
    liste_versions.change(fn=desarmer_relance, outputs=confirmation_restauration)
    liste_versions.change(fn=lambda: "", outputs=vue_changements)
    bouton_changements.click(fn=changements_version, inputs=[id_affiche, liste_versions], outputs=vue_changements)
    bouton_preparer_git.click(fn=archive_historique, inputs=id_affiche, outputs=[telecharger_git, vue_changements])
    bouton_annuler_restauration.click(fn=desarmer_relance, outputs=confirmation_restauration)
    bouton_confirmer_restauration.click(fn=confirmer_restauration, inputs=[id_affiche, liste_versions],
                                        outputs=[liste_versions, confirmation_restauration, message_versions])
    # Relecture des user stories : les questions du Product Owner, dans « Run en cours »
    id_affiche.change(fn=approbation_pour, inputs=id_affiche, outputs=bouton_relire)
    bouton_relire.click(fn=ouvrir_relecture, inputs=id_run, outputs=[resultat_state, onglets])
    resultat_state.change(fn=questions_pour, inputs=resultat_state,
                          outputs=[bloc_questions, texte_questions, *choix_questions, bouton_valider_reponses,
                                   bouton_repondre])
    bouton_repondre.click(fn=ouvrir_questions, outputs=[bloc_questions, bouton_repondre])
    bouton_replier.click(fn=replier_questions, outputs=[bloc_questions, bouton_repondre])
    resultat_state.change(fn=revue_pour, inputs=[resultat_state, decisions_us],
                          outputs=[decisions_us, liste_revue, resume_revue, editeur_us])
    bouton_action_us.click(fn=lambda v: v, inputs=action_us_cachee, outputs=action_us_cachee,
                           js="(valeur) => window.__autodevActionUS || ''"
                           ).then(fn=action_us, inputs=[action_us_cachee, resultat_state, decisions_us],
                                  outputs=[decisions_us, liste_revue, resume_revue, editeur_us, titre_edition,
                                           edition_description, edition_criteres, us_en_edition])
    bouton_enregistrer_us.click(fn=enregistrer_modification_us,
                                inputs=[us_en_edition, edition_description, edition_criteres, resultat_state,
                                        decisions_us],
                                outputs=[decisions_us, liste_revue, resume_revue, editeur_us, message_edition])
    bouton_annuler_us.click(fn=lambda: (gr.update(visible=False), ""), outputs=[editeur_us, message_edition])
    bouton_ajout_us.click(fn=ajouter_us,
                          inputs=[ajout_titre, ajout_description, ajout_criteres, ajout_po, resultat_state,
                                  decisions_us],
                          outputs=[decisions_us, liste_revue, resume_revue, message_ajout, ajout_titre,
                                   ajout_description, ajout_criteres])
    resultat_state.change(fn=decision_pour, inputs=resultat_state, outputs=[ligne_decision, texte_decision])
    bouton_valider_decision.click(fn=valider_decision_securite, inputs=[resultat_state, sections_choisies],
                                  outputs=sorties_run, concurrency_limit=None)
    bouton_tout_ignorer.click(fn=functools.partial(valider_decision_securite, tout_ignorer=True),
                              inputs=[resultat_state, sections_choisies], outputs=sorties_run, concurrency_limit=None)
    bouton_valider_reponses.click(fn=valider_reponses,
                                  inputs=[resultat_state, sections_choisies, decisions_us, *choix_questions],
                                  outputs=sorties_run, concurrency_limit=None)


def identifiants_formulaire() -> tuple[str, str] | None:
    """Identifiant et mot de passe du formulaire (.env), ou None s'ils manquent."""
    utilisateur = os.environ.get("GRADIO_AUTH_USER")
    mot_de_passe = os.environ.get("GRADIO_AUTH_PASSWORD")
    return (utilisateur, mot_de_passe) if utilisateur and mot_de_passe else None


def lancer_formulaire(**options):
    """Lance le formulaire, protege par mot de passe si .env le definit."""
    options.setdefault("css", CSS_AUTODEV)
    options.setdefault("head", HEAD_AUTODEV)
    identifiants = identifiants_formulaire()
    if identifiants:
        return demo.launch(auth=identifiants, **options)
    print(
        "ATTENTION: GRADIO_AUTH_USER / GRADIO_AUTH_PASSWORD non definis dans .env — "
        "le formulaire est lance SANS authentification. N'importe qui avec l'URL peut "
        "declencher le pipeline (et consommer tes credits API). Definis ces 2 variables "
        "dans .env pour proteger l'acces."
    )
    return demo.launch(**options)


if __name__ == "__main__":
    lancer_formulaire()
