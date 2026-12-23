import hashlib
import os
import re
import subprocess
import sys
import json
import shutil
from pathlib import Path
from src.agent_qa.appels_api import controler_appels_api
from src.agent_qa.interface_pages import controler_interface
from src.agent_qa.taille_fichiers import controler_taille_frontend
from src.common.schemas import ControleQA, RapportQA, RapportQAFrontend
from src.common.commandes_externes import problemes_securite_claude

def _env_sans_ros() -> dict:
    """Retire les chemins ROS de PYTHONPATH pour éviter que pytest ne charge
    les plugins launch_testing/launch_ros (qui dépendent de paquets absents du venv)."""
    env = os.environ.copy()
    pythonpath = env.get("PYTHONPATH", "")
    chemins_filtres = [
        p for p in pythonpath.split(os.pathsep) if p and "/opt/ros" not in p
    ]
    if chemins_filtres:
        env["PYTHONPATH"] = os.pathsep.join(chemins_filtres)
    else:
        env.pop("PYTHONPATH", None)
    return env


# Environnements des projets generes, hors de output/ (ni dans le zip ni dans git) : un par
# contenu de requirements.txt, garde d'un essai a l'autre pour ne pas tout reinstaller.
DOSSIER_VENVS = Path(os.environ.get("QA_VENVS", "checkpoints/venvs_qa"))


def _python_du_venv(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _nom_normalise(nom: str) -> str:
    return re.sub(r"[-_.]+", "-", nom).lower()


def _noms_requirements(texte: str) -> set[str]:
    """Noms des paquets d'un requirements.txt (sans versions, extras, marqueurs ni options)."""
    noms = set()
    for ligne in texte.splitlines():
        ligne = ligne.split("#")[0].strip()
        if not ligne or ligne.startswith("-") or "://" in ligne or ligne.startswith((".", "/")):
            continue
        m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", ligne)
        if m:
            noms.add(_nom_normalise(m.group(0)))
    return noms


def _paquets_du_venv(venv: Path) -> set[str]:
    """Paquets installes dans l'environnement lui-meme (pas ceux d'AutoDev qu'il laisse voir)."""
    noms = set()
    for dossier in [*venv.glob("lib/python*/site-packages"), venv / "Lib" / "site-packages"]:
        for info in dossier.glob("*.dist-info"):
            noms.add(_nom_normalise(info.name[: -len(".dist-info")].rsplit("-", 1)[0]))
    return noms


def _venv_complet(venv: Path, requirements: Path) -> bool:
    """Un environnement marque « installe » mais vide (ou abime) doit etre refait (issue #11)."""
    return (venv / ".installe").exists() and _noms_requirements(
        requirements.read_text(encoding="utf-8", errors="replace")) <= _paquets_du_venv(venv)


def _installer_dependances(dossier_code: str, env: dict) -> str:
    """Installe les dependances du backend genere dans un environnement a lui et renvoie
    le Python a utiliser pour pytest. Jamais dans l'environnement d'AutoDev (issue #6 :
    fastapi et starlette d'AutoDev retrogrades, interface cassee au redemarrage).
    L'environnement voit les paquets d'AutoDev (pytest et ses plugins), mais les versions
    demandees par le projet s'installent chez lui et passent devant."""
    requirements = Path(dossier_code, "requirements.txt")
    if not requirements.exists():
        return sys.executable
    empreinte = hashlib.sha256(requirements.read_bytes()).hexdigest()[:16]
    venv = (DOSSIER_VENVS / empreinte).resolve()
    python = _python_du_venv(venv)
    if not _venv_complet(venv, requirements):
        # --ignore-installed : les paquets du projet s'installent chez lui meme quand AutoDev (ou
        # une ancienne installation) les a deja ; sinon pip repond « deja satisfait » et l'environnement reste vide
        etapes = [([sys.executable, "-m", "venv", "--clear", "--system-site-packages", str(venv)], "creation"),
                  ([str(python), "-m", "pip", "install", "--ignore-installed", "-r", str(requirements)], "installation")]
        for commande, quoi in etapes:
            resultat = subprocess.run(commande, capture_output=True, text=True, env=env)
            if resultat.returncode != 0:
                raise RuntimeError(
                    f"Echec de l'{quoi} de l'environnement des dependances du backend genere ({requirements}).\n"
                    f"stdout : {resultat.stdout[-2000:]}\n"
                    f"stderr : {resultat.stderr[-2000:]}"
                )
        (venv / ".installe").write_text(requirements.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
    return str(python)


def lancer_tests(dossier_code: str) -> RapportQA:
    env = _env_sans_ros()
    python = _installer_dependances(dossier_code, env)

    # Le backend genere importe ses modules depuis sa racine (ex : `from app.main import app`)
    env["PYTHONPATH"] = os.pathsep.join(
        p for p in [os.path.abspath(dossier_code), env.get("PYTHONPATH")] if p
    )
    # Evite de relire le rapport d'un run precedent si pytest plante avant de l'ecrire
    for ancien in ("rapport_pytest.json", "coverage.json"):
        if os.path.exists(ancien):
            os.remove(ancien)

    resultat = subprocess.run(
        [python, "-m", "pytest", dossier_code, "--cov", dossier_code,
         "--cov-report=json", "--json-report", "--json-report-file=rapport_pytest.json"],
        capture_output=True, text=True, env=env,
    )

    if not os.path.exists("rapport_pytest.json"):
        raise RuntimeError(
            "pytest n'a pas produit de rapport (rapport_pytest.json manquant), "
            "probablement une erreur avant la collecte des tests.\n"
            f"Code de retour : {resultat.returncode}\n"
            f"stdout : {resultat.stdout[-2000:]}\n"
            f"stderr : {resultat.stderr[-2000:]}"
        )

    with open("rapport_pytest.json") as f:
        rapport = json.load(f)

    # Pas de coverage.json quand pytest s'interrompt (ex : erreur de collecte) :
    # couverture 0 et les erreurs ci-dessous sont renvoyees pour correction.
    couverture_pct = 0.0
    if os.path.exists("coverage.json"):
        with open("coverage.json") as f:
            couverture_pct = json.load(f)["totals"]["percent_covered"]

    tests_passes = rapport["summary"].get("passed", 0)
    # "error" : echec pendant le setup/teardown d'un test (ex : fixture qui plante)
    tests_echoues = rapport["summary"].get("failed", 0) + rapport["summary"].get("error", 0)
    erreurs = [
        t["nodeid"] for t in rapport.get("tests", []) if t["outcome"] in ("failed", "error")
    ]
    # Fichiers de test qui n'ont pas pu etre importes (ex : ImportError)
    erreurs += [
        f"Erreur de collecte {c['nodeid']} : {c.get('longrepr', '')[-1000:]}"
        for c in rapport.get("collectors", []) if c["outcome"] == "failed"
    ]
    if not os.path.exists("coverage.json") and not erreurs:
        erreurs.append(
            "pytest s'est interrompu sans mesurer la couverture.\n"
            f"stdout : {resultat.stdout[-2000:]}"
        )
    if rapport["summary"].get("total", tests_passes + tests_echoues) == 0:
        erreurs.append(
            f"Aucun test pytest trouve dans {dossier_code} : ecris des tests (dossier tests/, "
            "fichiers test_*.py) couvrant les endpoints de l'API."
        )

    # Controle sans IA : un appel a claude doit bloquer outils et connecteurs du compte
    erreurs += problemes_securite_claude(dossier_code)

    return RapportQA(
        tests_passes=tests_passes,
        tests_echoues=tests_echoues,
        couverture_pct=couverture_pct,
        succes=(len(erreurs) == 0),
        erreurs=erreurs,
    )


# --- Controle statique du frontend ---
# Le QA Frontend lit les fichiers sans les executer : les boutons et parcours
# sont testes ensuite dans un vrai navigateur par les Tests E2E.
DOSSIERS_IGNORES_FRONT = {"node_modules", ".git", "dist", "build", "test-results", "__pycache__"}
_BALISE = re.compile(r"<(script|link|img|a|input|select|textarea|label)\b([^>]*)>", re.IGNORECASE)
_ATTRIBUT = re.compile(r"""([a-zA-Z_:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""")
_LABEL_ENTOURANT = re.compile(r"<label\b[^>]*>(.*?)</label>", re.IGNORECASE | re.DOTALL)
_TYPES_SANS_LABEL = {"hidden", "submit", "button", "reset", "image"}
_LIENS_EXTERNES = ("http:", "https:", "//", "#", "data:", "mailto:", "tel:", "javascript:", "blob:")
_APPELS_API = [
    re.compile(r"""\bfetch\(\s*([`'"])(.*?)\1""", re.DOTALL),
    re.compile(r"""\b(?:axios|api|http|client)\.(?:get|post|put|patch|delete)\(\s*([`'"])(.*?)\1""", re.DOTALL),
]
_ROUTE_BACKEND = re.compile(r"""@\w+\.(?:get|post|put|patch|delete|api_route)\(\s*["']([^"']*)["']""")
_PREFIXE_ROUTEUR = re.compile(r"""APIRouter\([^)]*prefix\s*=\s*["']([^"']*)["']""")
MAX_AVERTISSEMENTS_ROUTES = 10
# Secrets ecrits dans le JavaScript : visibles par tout visiteur de la page
_SECRETS = [
    re.compile(r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"""(?i)\b(?:api[_-]?key|secret|password|mot_de_passe|token)\b["']?\s*[:=]\s*["'][^"'\s]{12,}["']"""),
]


def _attributs(texte: str) -> dict[str, str]:
    return {m.group(1).lower(): next(v for v in m.groups()[1:] if v is not None) for m in _ATTRIBUT.finditer(texte)}


def _fichiers_front(dossier: Path, motif: str) -> list[Path]:
    return sorted(f for f in dossier.rglob(motif)
                  if f.is_file() and not any(p in DOSSIERS_IGNORES_FRONT for p in f.relative_to(dossier).parts[:-1]))


def _lien_local_casse(page: Path, dossier: Path, cible: str) -> bool:
    cible = cible.strip()
    if not cible or cible.lower().startswith(_LIENS_EXTERNES) or "${" in cible or "{{" in cible:
        return False
    chemin = cible.split("#")[0].split("?")[0]
    if not chemin:
        return False
    fichier = (dossier / chemin.lstrip("/")) if chemin.startswith("/") else (page.parent / chemin)
    return not fichier.exists()


def _compter_page(page: Path, dossier: Path) -> tuple[int, int]:
    """Nombre de liens locaux et de champs de formulaire verifies dans une page."""
    html = page.read_text(encoding="utf-8", errors="replace")
    liens = champs = 0
    for m in _BALISE.finditer(html):
        balise, attributs = m.group(1).lower(), _attributs(m.group(2))
        href = attributs.get("href", "")
        cible = {"script": attributs.get("src"), "img": attributs.get("src"),
                 "link": href if "stylesheet" in attributs.get("rel", "").lower() else None,
                 "a": href if href.split("?")[0].split("#")[0].endswith(".html") else None}.get(balise)
        if cible and not cible.strip().lower().startswith(_LIENS_EXTERNES):
            liens += 1
        if balise in ("select", "textarea") or (
                balise == "input" and attributs.get("type", "text").lower() not in _TYPES_SANS_LABEL):
            champs += 1
    return liens, champs


def _secrets(fichiers_js: list[Path], dossier: Path) -> list[str]:
    """Cles, mots de passe ou jetons ecrits en clair dans le JavaScript (le secret n'est pas recopie)."""
    erreurs = []
    for fichier in fichiers_js:
        texte = fichier.read_text(encoding="utf-8", errors="replace")
        for motif in _SECRETS:
            trouve = motif.search(texte)
            if trouve:
                ligne = texte.count("\n", 0, trouve.start()) + 1
                erreurs.append(f"{fichier.relative_to(dossier).as_posix()} ligne {ligne} : secret ecrit dans le code "
                               "(cle, mot de passe ou jeton) : le lire depuis l'API, jamais dans le JavaScript")
                break
    return erreurs


def _controle(nom, erreurs, detail_ok, si_echec="Frontend") -> ControleQA:
    if erreurs:
        return ControleQA(nom=nom, resultat="echec", detail=" · ".join(erreurs[:3])
                          + (f" (et {len(erreurs) - 3} autre(s))" if len(erreurs) > 3 else ""), si_echec=si_echec)
    return ControleQA(nom=nom, resultat="ok", detail=detail_ok, si_echec=si_echec)


def _controler_page(page: Path, dossier: Path) -> list[str]:
    """Liens locaux casses et champs sans label d'une page HTML."""
    erreurs = []
    nom = page.relative_to(dossier).as_posix()
    html = page.read_text(encoding="utf-8", errors="replace")
    balises = [(m.group(0), m.group(1).lower(), _attributs(m.group(2))) for m in _BALISE.finditer(html)]
    ids_labels = {attributs["for"] for _, balise, attributs in balises if balise == "label" and attributs.get("for")}
    entoures = " ".join(_LABEL_ENTOURANT.findall(html))
    for texte, balise, attributs in balises:
        href = attributs.get("href", "")
        cible = {"script": attributs.get("src"), "img": attributs.get("src"),
                 "link": href if "stylesheet" in attributs.get("rel", "").lower() else None,
                 "a": href if href.split("?")[0].split("#")[0].endswith(".html") else None}.get(balise)
        if cible and _lien_local_casse(page, dossier, cible):
            erreurs.append(f"{nom} : <{balise}> pointe vers {cible}, fichier introuvable")
        if balise not in ("input", "select", "textarea"):
            continue
        if balise == "input" and attributs.get("type", "text").lower() in _TYPES_SANS_LABEL:
            continue
        if any(attributs.get(a) for a in ("aria-label", "aria-labelledby", "title")):
            continue
        identifiant = attributs.get("id")
        if (identifiant and identifiant in ids_labels) or texte in entoures:
            continue  # <label for="id">, ou champ place a l'interieur de son <label>
        nom_champ = identifiant or attributs.get("name") or balise
        erreurs.append(f"{nom} : le champ « {nom_champ} » n'a pas de label (<label for> ou aria-label)")
    return erreurs


def _segments(chemin: str) -> list[str]:
    chemin = re.sub(r"\$\{[^}]*\}|\{[^}]*\}|:\w+", "{}", chemin.split("?")[0].split("#")[0])
    return [s for s in chemin.strip("/").split("/") if s]


def _meme_route(appel: list[str], route: list[str]) -> bool:
    """Compare la fin des deux chemins ({} accepte tout) : le frontend peut ajouter un
    prefixe (/api), le backend un prefixe de routeur."""
    n = min(len(appel), len(route))
    if n == 0 or abs(len(appel) - len(route)) > 1:
        return False
    return all(a == r or "{}" in (a, r) for a, r in zip(appel[-n:], route[-n:]))


def _routes_backend(dossier_backend: Path) -> list[list[str]]:
    routes = []
    for fichier in _fichiers_front(dossier_backend, "*.py"):
        texte = fichier.read_text(encoding="utf-8", errors="replace")
        prefixe = (_PREFIXE_ROUTEUR.findall(texte) or [""])[0]
        for route in _ROUTE_BACKEND.findall(texte):
            routes.append(_segments(prefixe + route))
            routes.append(_segments(route))
    return routes


def _routes_inconnues(fichiers_js: list[Path], dossier: Path, dossier_backend: Path) -> list[str]:
    """Appels d'API du JavaScript dont aucune route FastAPI ne correspond (heuristique)."""
    routes = _routes_backend(dossier_backend)
    if not routes:
        return []
    avertissements, vus = [], set()
    for fichier in fichiers_js:
        texte = fichier.read_text(encoding="utf-8", errors="replace")
        for motif in _APPELS_API:
            for m in motif.finditer(texte):
                chemin = re.sub(r"^(\$\{[^}]*\}|https?://[^/]+)", "", m.group(2).strip()).split("?")[0]
                if not chemin.startswith("/") or re.search(r"\.(html|js|css|json|png|svg)$", chemin):
                    continue
                appel = _segments(chemin)
                cle = "/".join(appel)
                if not appel or cle in vus or any(_meme_route(appel, r) for r in routes):
                    continue
                vus.add(cle)
                avertissements.append(f"{fichier.relative_to(dossier).as_posix()} appelle {chemin} : "
                                      "aucune route du backend ne correspond")
    return avertissements[:MAX_AVERTISSEMENTS_ROUTES]


def lancer_tests_frontend(dossier_code: str, dossier_backend: str | None = None) -> RapportQAFrontend:
    """Controle statique du frontend genere (sans navigateur ni IA). Chaque controle a sa
    ligne dans le tableau « Controles ».
    Erreurs (renvoyees au Frontend Agent pour correction) : index.html manquant, page
    vide, syntaxe JavaScript (node --check), liens locaux casses (scripts, styles,
    images, pages), champs de formulaire sans label, secret ecrit dans le JavaScript, fichier de
    plus de 500 lignes, appel a l'API hors de js/api/, page sans viewport ou sans un seul h1
    (standards GENIELab).
    Avertissements (signales, ne bloquent pas) : Node absent, appels d'API sans route
    correspondante dans le backend."""
    dossier = Path(dossier_code)
    avertissements = []

    index_html = dossier / "index.html"
    pages = _fichiers_front(dossier, "*.html") if dossier.is_dir() else []
    fichiers_js = _fichiers_front(dossier, "*.js") if dossier.is_dir() else []
    fichiers_verifies = [str(index_html)] + [str(p) for p in pages if p != index_html] + [str(f) for f in fichiers_js]

    e_pages = [] if index_html.exists() else [f"{index_html} est manquant."]
    e_liens, e_labels, n_liens, n_champs = [], [], 0, 0
    for page in pages:
        if not page.read_text(encoding="utf-8", errors="replace").strip():
            e_pages.append(f"{page.relative_to(dossier).as_posix()} est vide.")
            continue
        for erreur in _controler_page(page, dossier):
            (e_liens if "pointe vers" in erreur else e_labels).append(erreur)
        liens, champs = _compter_page(page, dossier)
        n_liens, n_champs = n_liens + liens, n_champs + champs

    e_js = []
    node_bin = shutil.which("node")
    if node_bin:
        for fichier in fichiers_js:
            resultat = subprocess.run(
                [node_bin, "--check", str(fichier)],
                capture_output=True, text=True,
            )
            if resultat.returncode != 0:
                e_js.append(f"{fichier} : {resultat.stderr.strip()}")
    elif fichiers_js:
        avertissements.append("Node absent : la syntaxe JavaScript n'a pas ete verifiee.")
    e_secrets = _secrets(fichiers_js, dossier)

    routes = []
    if dossier_backend and Path(dossier_backend).is_dir():
        routes = _routes_inconnues(fichiers_js, dossier, Path(dossier_backend))
        avertissements.extend(routes)

    controles = [
        _controle("Pages présentes et non vides", e_pages,
                  f"index.html présent · {len(pages)} page(s), aucune vide"),
        (_controle("Syntaxe JavaScript", e_js, f"{len(fichiers_js)} fichier(s), node --check") if node_bin or not fichiers_js
         else ControleQA(nom="Syntaxe JavaScript", resultat="non verifie", detail="Node absent : non vérifié",
                         si_echec="Frontend")),
        _controle("Liens locaux", e_liens, f"{n_liens} lien(s) (scripts, styles, images, pages), aucun cassé"),
        _controle("Labels des champs", e_labels, f"{n_champs} champ(s), tous avec un label ou un aria-label"),
        _controle("Aucun secret dans le JavaScript", e_secrets,
                  f"aucune clé ni mot de passe écrit dans les {len(fichiers_js)} fichier(s) .js"),
    ]
    controle_taille, e_taille = controler_taille_frontend(dossier_code)
    controles.append(controle_taille)
    controles_api, e_appels, adresses_doubles = controler_appels_api(dossier_code)
    controles += controles_api
    avertissements.extend(adresses_doubles)
    controles_interface, e_interface, remarques_interface = controler_interface(dossier_code)
    controles += controles_interface
    avertissements.extend(remarques_interface)
    if dossier_backend and Path(dossier_backend).is_dir():
        controles.append(ControleQA(nom="Routes de l'API appelées", resultat="avertissement" if routes else "ok",
                                    detail=" · ".join(routes[:3]) if routes else "chaque appel correspond à une route du backend"))
    erreurs = e_pages + e_liens + e_labels + e_js + e_secrets + e_taille + e_appels + e_interface

    return RapportQAFrontend(
        fichiers_verifies=fichiers_verifies,
        succes=(len(erreurs) == 0),
        erreurs=erreurs,
        avertissements=avertissements,
        controles=controles,
    )
