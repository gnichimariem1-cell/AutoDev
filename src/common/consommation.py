"""Tokens consommes par Claude pendant un run.

Tous les appels `claude -p` des agents passent par executer_claude(), qui a la
meme signature que subprocess.run : elle demande la sortie JSON ligne par ligne
de Claude Code (--output-format stream-json --verbose), en tire la consommation
(ligne "result" : champ "usage" et cout) et le niveau des limites du compte
(ligne "rate_limit_event"), puis remet le texte de la reponse dans stdout, comme
avant. Les agents ne voient pas la difference.

Limites du compte (abonnement Claude seulement ; rien avec une cle d'API) : une
fenetre de 5 heures et une semaine glissante, chacune avec un taux d'utilisation
(0 a 1, au centieme) et une heure de remise a zero. Claude Code en donne un
releve par appel : la part d'un run est la hausse du taux entre son premier et
son dernier releve. C'est une estimation : elle compte aussi ce que le compte a
consomme ailleurs pendant le run, et pas la fin du dernier appel.

La consommation est rangee par run et par etape (noeud du graphe), dans
logs/tokens/<id_run>.jsonl (une ligne par appel). Le run et l'etape en cours
sont poses par le decorateur _proteger des noeuds (pendant()). Un appel fait
hors d'un run (ex. analyse de la demande avant le lancement) n'est pas compte.
Un appel coupe par le delai (TimeoutExpired) n'est pas compte non plus :
Claude Code ne renvoie rien dans ce cas.
"""
import contextlib
import contextvars
import json
import logging
import subprocess
import threading
import time
from pathlib import Path

from src.common.processus import executer_en_groupe

logger = logging.getLogger(__name__)

DOSSIER_TOKENS = Path("logs") / "tokens"
CHAMPS = ("entree", "sortie", "cache_ecrit", "cache_lu")
# Fenetres de limite connues -> libelle (les autres sont gardees telles quelles)
FENETRES = {"five_hour": "5 h", "seven_day": "semaine"}

_run_courant: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("run_courant", default=None)
_verrou = threading.Lock()


@contextlib.contextmanager
def pendant(id_run: str | None, etape: str):
    """Les appels a Claude faits dans ce bloc sont comptes pour ce run et cette etape."""
    jeton = _run_courant.set((id_run, etape) if id_run else None)
    try:
        yield
    finally:
        _run_courant.reset(jeton)


def _fichier(id_run: str) -> Path:
    return DOSSIER_TOKENS / f"{Path(id_run).name}.jsonl"


def _lire_reponse(stdout: str) -> tuple[dict | None, dict]:
    """(ligne "result" de Claude Code, sinon None ; dernier releve des limites, sinon {})."""
    reponse, limites = None, {}
    for texte in (stdout or "").splitlines():
        try:
            donnees = json.loads(texte)
        except ValueError:
            continue
        if not isinstance(donnees, dict):
            continue
        if donnees.get("type") == "result" and "usage" in donnees:
            reponse = donnees
        elif donnees.get("type") == "rate_limit_event":
            fenetres = (donnees.get("rate_limit_info") or {}).get("unifiedWindows") or {}
            limites = {nom: {"utilisation": float(f.get("utilization") or 0), "reset": int(f.get("resetsAt") or 0)}
                       for nom, f in fenetres.items() if isinstance(f, dict) and "utilization" in f}
    return reponse, limites


def _ligne(reponse: dict, etape: str, limites: dict) -> dict:
    usage = reponse.get("usage") or {}
    return {
        "date": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "etape": etape,
        "entree": int(usage.get("input_tokens") or 0),
        "sortie": int(usage.get("output_tokens") or 0),
        "cache_ecrit": int(usage.get("cache_creation_input_tokens") or 0),
        "cache_lu": int(usage.get("cache_read_input_tokens") or 0),
        "cout_usd": float(reponse.get("total_cost_usd") or 0),
        "modeles": sorted((reponse.get("modelUsage") or {}).keys()),
        "duree_ms": int(reponse.get("duration_ms") or 0),
        "limites": limites,
    }


def enregistrer(reponse: dict, limites: dict | None = None) -> None:
    courant = _run_courant.get()
    if not courant:
        return
    id_run, etape = courant
    ligne = _ligne(reponse, etape, limites or {})
    try:
        with _verrou:
            DOSSIER_TOKENS.mkdir(parents=True, exist_ok=True)
            with _fichier(id_run).open("a", encoding="utf-8") as f:
                f.write(json.dumps(ligne, ensure_ascii=False) + "\n")
    except OSError as e:
        logger.warning("Consommation de tokens non enregistree pour %s : %s", id_run, e)


def executer_claude(commande: list[str], **options) -> subprocess.CompletedProcess:
    """subprocess.run(commande, **options) pour un appel `claude -p`, avec la consommation comptee.
    stdout contient le texte de la reponse, comme sans --output-format."""
    # options (dont check) : celles de l'appelant, comme pour subprocess.run.
    # L'agent tourne dans son propre groupe de processus : rien de ce qu'il lance ne lui survit (issue #8).
    resultat = executer_en_groupe([*commande, "--output-format", "stream-json", "--verbose"], **options)
    reponse, limites = _lire_reponse(resultat.stdout)
    if reponse is None:
        return resultat  # pas la sortie JSON de Claude Code (ex. message d'erreur brut) : rendue telle quelle
    enregistrer(reponse, limites)
    texte = reponse.get("result")
    return subprocess.CompletedProcess(resultat.args, resultat.returncode,
                                       stdout=texte if isinstance(texte, str) else "", stderr=resultat.stderr)


def consommation_du_run(id_run: str) -> dict:
    """Totaux du run : {"total": {...}, "par_etape": {etape: {...}}, "appels": n, "limites": {...}}.
    Chaque bloc a entree, sortie, cache_ecrit, cache_lu, tokens (leur somme) et cout_usd.
    limites : par fenetre (voir part_des_limites), vide sans releve (cle d'API).
    Vide ({}) si aucun appel n'a ete compte."""
    try:
        lignes = _fichier(id_run).read_text(encoding="utf-8").splitlines() if id_run else []
    except OSError:
        return {}
    total, par_etape, appels, releves = _vide(), {}, 0, []
    for texte in lignes:
        try:
            ligne = json.loads(texte)
        except ValueError:
            continue
        appels += 1
        if ligne.get("limites"):
            releves.append(ligne["limites"])
        for bloc in (total, par_etape.setdefault(ligne.get("etape", ""), _vide())):
            for champ in CHAMPS:
                bloc[champ] += int(ligne.get(champ) or 0)
                bloc["tokens"] += int(ligne.get(champ) or 0)
            bloc["cout_usd"] += float(ligne.get("cout_usd") or 0)
    if not appels:
        return {}
    return {"total": total, "par_etape": par_etape, "appels": appels, "limites": part_des_limites(releves)}


def part_des_limites(releves: list[dict]) -> dict:
    """Releves des limites, dans l'ordre des appels -> par fenetre :
    {"part": hausse du taux pendant le run (0 a 1), "actuel": dernier taux, "reset": sa remise a zero}.
    Quand la fenetre a ete remise a zero entre deux releves, le taux du nouveau releve est
    compte en entier (tout ce qui a ete consomme depuis la remise a zero)."""
    fenetres = {}
    for releve in releves:
        for nom, mesure in releve.items():
            precedent = fenetres.get(nom)
            if precedent is None:
                fenetres[nom] = {"part": 0.0, "actuel": mesure["utilisation"], "reset": mesure["reset"]}
                continue
            if mesure["reset"] == precedent["reset"]:
                precedent["part"] += max(0.0, mesure["utilisation"] - precedent["actuel"])
            else:
                precedent["part"] += mesure["utilisation"]
            precedent["actuel"], precedent["reset"] = mesure["utilisation"], mesure["reset"]
    return fenetres


def _vide() -> dict:
    return {**{champ: 0 for champ in CHAMPS}, "tokens": 0, "cout_usd": 0.0}
