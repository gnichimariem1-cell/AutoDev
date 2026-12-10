"""Agent Securite, partie sans IA : controles qui lisent les fichiers generes, sans lancer
l'application. Chaque controle renvoie un ControleQA (meme tableau que les QA).

- Failles dans le code Python (bandit) : grave -> bloquant (Developer) ; moyen -> signale.
- Bibliotheques a failles connues (pip-audit, base mondiale des CVE) : une faille avec une
  version corrigee -> bloquant (Developer met a jour requirements.txt) ; sans correctif -> signale.
- Secrets dans tout le projet : cle d'API, cle privee, jeton -> bloquant (l'agent qui a ecrit
  le fichier) ; mot de passe ecrit dans un fichier -> signale (souvent un compte de demo).
- Docker bien ferme : conteneur privilegie -> bloquant (Dockerization) ; image sans version
  fixe, base de donnees joignable hors de Docker -> signales.

Un outil absent ou injoignable donne « non verifie » : jamais un faux « OK ».
Les dossiers de tests ne sont pas analyses : leurs mots de passe sont des comptes de test.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import yaml

from src.agent_securite.cors import controler_cors
from src.agent_qa.controles_code import analyser_bandit, _resume
from src.agent_securite import revue_ia
from src.agent_securite.decisions import consigne
from src.common.schemas import ControleQA, RapportSecurite

PIP_AUDIT_TIMEOUT = int(os.environ.get("PIP_AUDIT_TIMEOUT", 300))
IGNORES = {"node_modules", ".git", "__pycache__", ".venv", "venv", "tests", "e2e", ".pytest_cache"}
EXTENSIONS = {".py", ".js", ".ts", ".html", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".conf",
              ".sh", ".txt", ".md", ".example"}
NOMS = {"Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", ".env.example"}

# Forme reconnaissable : c'est forcement un secret
SECRETS_SURS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "clé privée"),
    (re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}"), "clé d'API"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "clé AWS"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36}\b"), "jeton GitHub"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), "jeton Slack"),
]
# Mot de passe ou secret ecrit en clair : souvent un compte de demo, donc seulement signale
_CLES = r"(?i)\b(?:\w+_)?(?:password|passwd|pwd|mot_?de_?passe|secret(?:_key)?|api_?key|token|jwt_secret)\b[\"']?\s*[:=]\s*"
# Dans le code, seule une valeur entre guillemets compte (pas « password = Column(...) ») ;
# dans un fichier de configuration (.yml, .env.example), une valeur nue compte aussi
MOT_DE_PASSE_CODE = re.compile(_CLES + r"[\"']([^\"'\s]{8,})[\"']")
MOT_DE_PASSE_CONFIG = re.compile(_CLES + r"[\"']?([^\"'\s,}#]{8,})")
CODE = {".py", ".js", ".ts", ".html"}
FAUX_SECRETS = ("change", "exemple", "example", "xxx", "your", "votre", "<", "${", "os.environ", "getenv",
                "settings.", "config.", "none", "null", "true", "false", "remplacer", "todo")
IMAGES_BASE = ("postgres", "mysql", "mariadb", "mongo", "redis")


def _fichiers(dossier: Path):
    for chemin in sorted(dossier.rglob("*")):
        if any(p in IGNORES for p in chemin.relative_to(dossier).parts[:-1]) or not chemin.is_file():
            continue
        if chemin.name == ".env" or (chemin.name.startswith(".env.") and chemin.name != ".env.example"):
            continue  # le vrai .env est voulu (jamais versionne, jamais telecharge)
        if chemin.suffix in EXTENSIONS or chemin.name in NOMS:
            yield chemin


def agent_du_fichier(relatif: str) -> str:
    """Qui corrige un fichier : le Frontend, la Dockerization, ou le Developer."""
    nom = relatif.rsplit("/", 1)[-1]
    if relatif.startswith("frontend/"):
        return "Frontend"
    if nom.startswith(("Dockerfile", "docker-compose", "compose.")) or nom == ".dockerignore":
        return "Dockerization"
    return "Developer"


def chercher_secrets(dossier_docker: str) -> tuple[list[tuple[str, str]], list[str], int]:
    """(secrets surs [(texte, agent)], mots de passe ecrits, nombre de fichiers lus)."""
    dossier = Path(dossier_docker)
    surs, mots_de_passe, lus = [], [], 0
    for fichier in _fichiers(dossier):
        try:
            texte = fichier.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lus += 1
        relatif = fichier.relative_to(dossier).as_posix()
        for numero, ligne in enumerate(texte.splitlines(), 1):
            sur = next((quoi for motif, quoi in SECRETS_SURS if motif.search(ligne)), None)
            if sur:
                surs.append((f"{relatif} ligne {numero} : {sur} écrite dans le fichier", agent_du_fichier(relatif)))
                continue
            trouve = (MOT_DE_PASSE_CODE if fichier.suffix in CODE else MOT_DE_PASSE_CONFIG).search(ligne)
            if trouve and not any(f in trouve.group(1).lower() for f in FAUX_SECRETS):
                mots_de_passe.append(f"{relatif} ligne {numero} : mot de passe ou secret écrit en clair")
    return surs, mots_de_passe, lus


def analyser_dependances(dossier_backend: str) -> tuple[list[str], list[str], bool, str]:
    """pip-audit sur requirements.txt : (failles avec correctif, failles sans correctif,
    verifie, raison si non verifie)."""
    exigences = Path(dossier_backend) / "requirements.txt"
    pip_audit = shutil.which("pip-audit")
    if not exigences.exists():
        return [], [], False, "pas de requirements.txt dans le backend"
    if not pip_audit:
        return [], [], False, "pip-audit absent : non vérifié"
    try:
        resultat = subprocess.run([pip_audit, "-r", str(exigences), "-f", "json", "--progress-spinner", "off"],
                                  capture_output=True, text=True, timeout=PIP_AUDIT_TIMEOUT)
        dependances = json.loads(resultat.stdout or "{}").get("dependencies", [])
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return [], [], False, "pip-audit n'a pas pu joindre la base des failles : non vérifié"
    corrigeables, sans_correctif = [], []
    for dep in dependances:
        for faille in dep.get("vulns", []) or []:
            correctif = faille.get("fix_versions") or []
            texte = f"{dep.get('name')} {dep.get('version')} : faille {faille.get('id', '?')}"
            if correctif:
                corrigeables.append(f"{texte}, corrigée en {correctif[0]}")
            else:
                sans_correctif.append(f"{texte}, sans version corrigée pour l'instant")
    return corrigeables, sans_correctif, True, ""


def controler_docker(dossier_docker: str) -> tuple[list[str], list[str], int]:
    """(problemes bloquants, avertissements, fichiers Docker lus)."""
    dossier = Path(dossier_docker)
    bloquants, avertissements, lus = [], [], 0
    for dockerfile in _fichiers(dossier):
        if not dockerfile.name.startswith("Dockerfile"):
            continue
        lus += 1
        relatif = dockerfile.relative_to(dossier).as_posix()
        for ligne in dockerfile.read_text(encoding="utf-8", errors="ignore").splitlines():
            mots = ligne.strip().split()
            if len(mots) >= 2 and mots[0].upper() == "FROM":
                image = mots[1]
                nom = image.split("/")[-1]
                if "@" not in image and (":" not in nom or nom.endswith(":latest")):
                    avertissements.append(f"{relatif} : image {image} sans version fixe")
    for nom in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        fichier = dossier / nom
        if not fichier.exists():
            continue
        lus += 1
        try:
            services = (yaml.safe_load(fichier.read_text(encoding="utf-8")) or {}).get("services") or {}
        except yaml.YAMLError:
            continue
        for service, config in services.items():
            config = config or {}
            if config.get("privileged"):
                bloquants.append(f"{nom} : le service {service} est privilégié (privileged: true)")
            image = str(config.get("image", "")).lower()
            if image.split("/")[-1].startswith(IMAGES_BASE) and config.get("ports"):
                avertissements.append(f"{nom} : la base de données {service} est joignable hors de Docker (ports)")
    return bloquants, avertissements, lus


def controler_securite_statique(dossier_backend: str, dossier_docker: str):
    """Les 5 controles sans IA qui lisent les fichiers. Renvoie (controles, erreurs bloquantes
    par agent {agent: [erreurs]}, avertissements)."""
    controles, bloquants, avertissements = [], {}, []

    def bloquer(agent, erreur):
        bloquants.setdefault(agent, []).append(erreur)

    graves, moyens, present = analyser_bandit(Path(dossier_backend))
    if not present:
        controles.append(ControleQA(nom="Failles dans le code Python", resultat="non verifie",
                                    detail="bandit absent : non vérifié", si_echec="Developer"))
    else:
        controles.append(ControleQA(
            nom="Failles dans le code Python", resultat="echec" if graves else "avertissement" if moyens else "ok",
            detail=_resume(graves + moyens) if graves or moyens
            else "bandit : aucun mot de passe en dur, aucune requête SQL construite à la main", si_echec="Developer"))
        for e in graves:
            bloquer("Developer", f"Securite (grave) : {e}")
        avertissements += [f"Securite (moyen) : {e}" for e in moyens]

    corrigeables, sans_correctif, verifie, raison = analyser_dependances(dossier_backend)
    if not verifie:
        controles.append(ControleQA(nom="Bibliothèques à failles connues", resultat="non verifie", detail=raison,
                                    si_echec="Developer"))
    else:
        controles.append(ControleQA(
            nom="Bibliothèques à failles connues",
            resultat="echec" if corrigeables else "avertissement" if sans_correctif else "ok",
            detail=_resume(corrigeables + sans_correctif) if corrigeables or sans_correctif
            else "pip-audit : aucune faille connue dans requirements.txt", si_echec="Developer"))
        for e in corrigeables:
            bloquer("Developer", f"Bibliotheque a faille connue : {e} : mettre a jour requirements.txt")
        avertissements += [f"Bibliotheque a faille connue : {e}" for e in sans_correctif]

    surs, mots_de_passe, lus = chercher_secrets(dossier_docker)
    controles.append(ControleQA(
        nom="Secrets dans tout le projet", resultat="echec" if surs else "avertissement" if mots_de_passe else "ok",
        detail=_resume([t for t, _ in surs] + mots_de_passe) if surs or mots_de_passe
        else f"{lus} fichier(s) lu(s), aucune clé ni mot de passe écrit", si_echec="agent qui a écrit le fichier"))
    for texte, agent in surs:
        bloquer(agent, f"Secret ecrit dans le code : {texte} : le lire depuis une variable d'environnement")
    avertissements += [f"Secret : {e}" for e in mots_de_passe]

    problemes, conseils, lus_docker = controler_docker(dossier_docker)
    if not lus_docker:
        controles.append(ControleQA(nom="Docker bien fermé", resultat="non verifie",
                                    detail="aucun fichier Docker trouvé", si_echec="Dockerization"))
    else:
        controles.append(ControleQA(
            nom="Docker bien fermé", resultat="echec" if problemes else "avertissement" if conseils else "ok",
            detail=_resume(problemes + conseils) if problemes or conseils
            else "aucun service privilégié · images à version fixe · base de données non exposée",
            si_echec="Dockerization"))
        for e in problemes:
            bloquer("Dockerization", f"Docker : {e}")
        avertissements += [f"Docker : {e}" for e in conseils]

    ouverts, larges, cors_trouve = controler_cors(dossier_backend)
    controles.append(ControleQA(
        nom="CORS limité", resultat="echec" if ouverts else "avertissement" if larges else "ok",
        detail=_resume(ouverts + larges) if ouverts or larges
        else "origines autorisées listées" if cors_trouve else "pas de CORS dans le backend", si_echec="Developer"))
    for e in ouverts:
        bloquer("Developer", f"CORS ouvert a tous avec identifiants : {e} : lister les origines autorisees")
    avertissements += [f"CORS : {e}" for e in larges]
    return controles, bloquants, avertissements


def auto_actif() -> bool:
    """Mode mixte (par defaut) : SECURITE_AUTO=0 dans .env laisse toutes les remarques a l'utilisateur."""
    return os.environ.get("SECURITE_AUTO", "1").strip().lower() not in ("0", "non", "false", "no")


INTERPRETATION = re.compile(r"(?i)\b(si|clarifier|clarifiez|à confirmer|a confirmer|à préciser|a preciser|selon la règle)\b")


def pause_active() -> bool:
    """Pause « a decider » apres la Securite (par defaut). SECURITE_PAUSE=0 dans .env : pas de pause."""
    return os.environ.get("SECURITE_PAUSE", "1").strip().lower() not in ("0", "non", "false", "no")


def a_decider(rapport) -> list:
    """Remarques de Claude qui attendent une decision (ni envoyees seules, ni deja decidees)."""
    return [r for r in getattr(rapport, "remarques", None) or [] if not r.auto and not r.decision]


def remarque_sure(remarque, user_stories) -> bool:
    """Confiance forte ET contraire a une user story approuvee (Claude doit la citer) : c'est
    un defaut, pas un avis. L'orchestrateur l'envoie seul a l'agent du fichier."""
    ids = {us.id for us in getattr(user_stories, "user_stories", None) or []}
    if remarque.confiance != "forte" or remarque.user_story not in ids:
        return False
    # Une proposition conditionnelle (« si seuls les projets dirigés… », « ou clarifier la règle »)
    # est une question d'interpretation, pas un defaut certain : elle reste a decider
    return not INTERPRETATION.search(f"{remarque.proposition} {remarque.explication}")


def controler_securite(dossier_backend: str, dossier_docker: str, regressions: list[str] | None = None,
                       user_stories=None, corriger_seul: bool = True, relire: bool = True) -> RapportSecurite:
    """L'etape Securite du pipeline. regressions : ce que la derniere correction a casse
    (tests du backend, QA frontend) : a reparer avant de continuer. La revue par Claude
    n'est faite que quand les controles sans IA passent (pas d'appel paye pour rien).
    corriger_seul : mode mixte pour cet essai (faux au dernier essai : ce qui reste est a decider).
    relire : faux apres tes choix (pause « a decider ») : pas de nouvelle relecture par Claude."""
    controles, bloquants, avertissements = controler_securite_statique(dossier_backend, dossier_docker)
    if regressions:
        controles.append(ControleQA(nom="Tests toujours verts après la correction", resultat="echec",
                                    detail=_resume(regressions), si_echec="Developer"))
        bloquants.setdefault("Developer", []).extend(
            f"La correction de securite a casse : {r}" for r in regressions)
    remarques = []
    if not relire:
        pass  # la relecture et ses remarques sont reprises de l'essai d'avant (voir noeud_securite)
    elif bloquants:
        controles.append(ControleQA(nom=revue_ia.NOM, resultat="non verifie",
                                    detail="faite quand les contrôles sans IA passent"))
    else:
        revue, remarques = revue_ia.revue_owasp(dossier_backend, user_stories)
        if corriger_seul and auto_actif():
            remarques = [r.model_copy(update={"auto": True}) if remarque_sure(r, user_stories) else r
                         for r in remarques]
        sures = [r for r in remarques if r.auto]
        if sures:
            revue = revue.model_copy(update={"detail": revue.detail + f" · {len(sures)} envoyée(s) automatiquement"})
        controles.append(revue)
        for r in sures:
            agent = agent_du_fichier(f"backend/{r.fichier}")
            bloquants.setdefault(agent, []).append(consigne(r))
        avertissements += [f"Revue IA {r.id} ({r.categorie}) : {r.fichier} ligne {r.ligne} : {r.probleme}"
                           for r in remarques if not r.auto]
    erreurs = [e for liste in bloquants.values() for e in liste]
    return RapportSecurite(succes=not erreurs, erreurs=erreurs, avertissements=avertissements,
                           controles=controles, corrections=bloquants, remarques=remarques)
