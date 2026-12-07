# AutoDev — génération d'applications par agents IA

AutoDev transforme une demande écrite dans un formulaire en une application web complète : backend FastAPI, frontend HTML/CSS/JavaScript, tests et configuration Docker. Le travail est fait par une chaîne d'agents spécialisés, orchestrés par LangGraph, qui se vérifient et se corrigent entre eux.

## Sommaire

- [Le pipeline](#le-pipeline)
- [Architecture du code](#architecture-du-code)
- [Prérequis](#prérequis)
- [Configuration (.env)](#configuration-env)
- [Lancer AutoDev avec Docker](#lancer-autodev-avec-docker)
- [Utiliser l'interface](#utiliser-linterface)
- [L'application générée](#lapplication-générée)
- [Tests](#tests)
- [Lancer sans Docker](#lancer-sans-docker)
- [Bonnes pratiques et limites connues](#bonnes-pratiques-et-limites-connues)

## Le pipeline

Chaque run passe par 13 étapes. L'orchestrateur transmet le travail d'un agent au suivant dans un état partagé et le sauvegarde après chaque étape. Le run s'arrête deux fois pour l'utilisateur : après le Product Owner (approbation des user stories) et, s'il reste des remarques de sécurité à trancher, après la Sécurité.

| # | Étape | Technologie | Rôle |
|---|---|---|---|
| 1 | Product Owner | Claude Code | Écrit les user stories, leurs priorités (MoSCoW) et leurs critères d'acceptation, et liste les choix qu'il a faits seul sous forme de questions |
| 2 | Approbation | L'utilisateur | Relit les user stories : confirmer, refuser, modifier, ajouter, répondre aux questions. Aucun code n'est écrit avant l'accord (statut A APPROUVER) |
| 3 | Architect | Claude Code | Choisit la stack, découpe l'application en modules et écrit le contrat d'API, sans écrire de code |
| 4 | Test Agent | Claude Code | Écrit le plan de test et les tests pytest **avant** le code (TDD) ; seul agent autorisé à corriger un test |
| 5 | Developer | Claude Code | Écrit le backend FastAPI pour faire passer les tests, sans pouvoir les modifier |
| 6 | QA Backend | pytest, coverage, ruff, bandit (sans IA) | Retire les imports inutiles, lance les tests, mesure la couverture, puis contrôle le code (erreurs graves, failles, modules prévus par l'Architect, user stories testées) |
| 7 | Frontend | Claude Code | Écrit l'interface HTML/CSS/JavaScript qui appelle l'API |
| 8 | QA Frontend | Contrôles statiques (sans IA) | Pages non vides, syntaxe JavaScript, liens cassés, champs sans label, secrets dans le JavaScript ; appels d'API sans route signalés |
| 9 | Dockerization | Claude Code (lecture/écriture seulement) | Écrit `Dockerfile`, `docker-compose.yml` et `.env` pour backend + frontend + base |
| 10 | Validation Docker | Docker (sans IA) | Construit et démarre l'application, vérifie que les services répondent et ne tournent pas en root |
| 11 | Sécurité | bandit, pip-audit, secrets, Docker (sans IA), puis revue OWASP Top 10 par Claude | Bloque une faille sûre ; les remarques de Claude sont corrigées seules si elles sont sûres, sinon le run s'arrête (A DECIDER) pour que l'utilisateur envoie ou ignore chacune |
| 12 | Agent E2E | Claude Code | Écrit des scénarios de bout en bout : l'API (httpx) et les pages dans un navigateur (Playwright) |
| 13 | Tests E2E | Docker + pytest + Chromium (sans IA) | Démarre l'application et joue les scénarios comme un vrai utilisateur |

**Avant le run : analyse de la demande.** Quand on clique sur « Lancer » ou « Ajouter à la file d'attente », le Product Owner (Claude, quelques secondes) vérifie d'abord que la demande dit clairement quoi construire. Des règles simples (description très courte, mots fourre-tout, moins de deux fonctionnalités concrètes) l'empêchent d'être trop indulgent :

- **claire** : le run part, ou le projet entre dans la file ;
- **ambiguë** : aucun run n'est lancé ; le PO propose 2 ou 3 scénarios complets. En choisir un remplit le formulaire, qu'on relit, modifie si besoin, puis lance. Le run garde la trace de la demande d'origine et du scénario choisi ;
- **trop vague**, ou « Aucun ne me convient » : aucun run, le PO pose ses questions et l'on complète le formulaire.

Une demande floue n'entre donc jamais dans la file et ne consomme aucun run. Si une demande non analysée arrive quand même au pipeline (**Relancer** d'un ancien run, projet mis en file avant cette analyse), le PO la vérifie au début du run et l'arrête au statut **A PRECISER** si elle est floue, après ce seul appel. `ANALYSE_DEMANDE=0` désactive l'analyse.

**Boucles de correction** (`MAX_TENTATIVES`, 3 par défaut) :

```
QA Backend        --échec-->  Developer       (puis Test Agent si les tests sont en cause)
QA Frontend       --échec-->  Frontend
Validation Docker --échec-->  Dockerization
Sécurité          --échec-->  agent qui a écrit le fichier (Developer, Frontend ou Dockerization)
Tests E2E         --échec-->  Agent E2E (scénario mal écrit), Developer (API) ou Frontend (page)
```

Les tests sont toujours écrits avant le code (Test Agent puis Developer).

Une erreur de la machine (port occupé, Docker arrêté) n'est pas envoyée à un agent : le run s'arrête avec un message qui dit quoi corriger, puis on clique sur **Relancer**.

Le graphe peut être affiché avec `make graphe`. Le détail des étapes est dans [`docs/pipeline.md`](docs/pipeline.md).

## Architecture du code

Organisation MVC :

- **Vue** : `src/agent_form/app.py`, l'interface Gradio (formulaire, suivi du run, liste des runs).
- **Contrôleur** : `src/agent_orchestrateur/`, l'orchestrateur LangGraph.
  - `graphe.py` : les étapes et les flèches du graphe ;
  - `noeuds.py` : l'appel de chaque agent ;
  - `routage.py` : le choix de l'étape suivante (suite, correction, arrêt) ;
  - `etat.py` : l'état partagé ;
  - `sauvegarde.py` : la sauvegarde SQLite après chaque étape ;
  - `orchestrateur.py` : lancement, reprise, rejeu, archivage, historique des runs.
- **Modèle** : les agents, un dossier chacun dans `src/` : `agent_po`, `agent_architect`, `agent_test`, `agent_dev`, `agent_qa`, `agent_frontend`, `agent_dockerization`, `agent_validation_docker`, `agent_securite`, `agent_e2e`.
- **Commun** : `src/common/schemas.py`, les formats échangés entre agents (Pydantic).

```
AutoDev/
├── src/                  code d'AutoDev (Vue, Contrôleur, agents)
├── tests/                tests automatiques d'AutoDev (IA simulée)
├── docs/                 documentation du pipeline
├── regles/               regles de chaque agent, un fichier par agent (voir regles/README.md)
├── output/               application générée par le dernier run (non versionné)
├── archives/             applications des runs précédents (non versionné)
├── checkpoints/          sauvegardes des runs, pipeline.sqlite (non versionné)
├── logs/                 journal pipeline.log
├── docker-compose.yml             lancement d'AutoDev
├── docker-compose.validation.yml  accès au Docker du PC pour la Validation Docker
└── .env.example          modèle de configuration
```

## Prérequis

- **Docker Desktop** (ou Docker Engine avec Compose v2).
- **Un compte Claude** (session Claude Code) ou une clé API Anthropic.

## Configuration (.env)

```bash
cp .env.example .env
```

Puis remplir `.env`. Ce fichier contient des secrets : il n'est jamais versionné (vérifié par l'intégration continue).

| Variable | Rôle |
|---|---|
| `GRADIO_AUTH_USER`, `GRADIO_AUTH_PASSWORD` | Identifiants de connexion au formulaire (obligatoires) |
| `ANTHROPIC_API_KEY` ou `CLAUDE_CONFIG_DIR` | Compte utilisé par les agents Claude Code (clé API, ou session dédiée) |
| `DOCKER_VALIDATION_HOST` | Hôte où joindre l'application pendant la Validation Docker |
| `DOCKER_BUILD_TIMEOUT`, `DOCKER_DEMARRAGE_TIMEOUT` | Délais de la Validation Docker (secondes) |
| `CHECKPOINT_DB` | Fichier de sauvegarde des runs |
| `ESSAIS_AGENT`, `ATTENTE_RELANCE` | Relance automatique d'un agent après une erreur passagère |
| `ANALYSE_DEMANDE`, `ANALYSE_MODELE`, `ANALYSE_TIMEOUT` | Analyse de la demande avant le run (1 = activée), modèle Claude utilisé (vide = celui par défaut), délai (secondes) |
| `E2E_ACTIF`, `E2E_TIMEOUT` | Tests de bout en bout (1 = activés) et leur durée maximale (secondes) |
| `REVUE_SECURITE_IA` | Revue OWASP de Claude dans l'étape Sécurité (0 = sans revue) |
| `SECURITE_AUTO` | Remarques sûres corrigées seules (0 = toutes à décider) |
| `SECURITE_PAUSE` | Arrêt A DECIDER pour les remarques à trancher (0 = pas d'arrêt) |
| `HISTORIQUE_GIT` | Chaque version du code est aussi un commit git, à côté de `output/` (0 = désactivé) |

Après une modification de `.env`, recréer le conteneur : `docker compose up -d --force-recreate`.

## Lancer AutoDev avec Docker

```bash
docker compose -f docker-compose.yml -f docker-compose.validation.yml up -d --build
```

Le second fichier donne au conteneur l'accès au Docker du PC. Sans lui, la Validation Docker affiche « NON EFFECTUEE ».

Première fois seulement, connecter Claude Code dans le conteneur :

```bash
docker compose exec -it autodev claude
# puis taper /login et suivre les instructions
```

Vérifier la connexion :

```bash
docker compose exec autodev claude -p "reponds juste OK"
```

Le formulaire est sur **http://localhost:7860**.

Raccourcis : `make docker-build`, `make docker-up`, `make docker-logs`, `make docker-down`.

## Utiliser l'interface

L'interface a trois onglets :

1. **Nouveau projet** : décrire le projet (titre, description, utilisateurs cibles, fonctionnalités clés, interface) puis **Lancer le pipeline**. Un texte vide, trop long, ou qui tente de donner des ordres à l'IA est refusé avant tout appel à l'IA.
2. **Run en cours** : statut, chronomètre, barre des 13 étapes, une carte par agent, et le détail (user stories, architecture, plan de test, contrôles, remarques de sécurité, erreurs). C'est là qu'on approuve les user stories et qu'on décide des remarques de sécurité.
3. **Runs existants** : la liste des runs. Un clic affiche le résultat d'un run. Le bouton **Relancer** :
   - reprend un run planté ou interrompu là où il s'est arrêté ;
   - ou repart d'une étape choisie après la modification d'un agent.

   Les étapes déjà réussies ne sont ni refaites ni repayées. Une annonce dit ce qui sera refait avant de confirmer.
   - **Demander une modification** d'un run terminé : un nouveau run repart du code d'origine ;
   - **Versions du code** : la version gardée après chaque étape, à restaurer ou à télécharger avec l'historique git.

Chaque run a un identifiant unique (titre + date + heure + 4 caractères), écrit dans `output/.id_run` et dans `logs/pipeline.log`.

## L'application générée

L'application du dernier run est dans `output/` :

```
output/
├── backend/        API FastAPI, tests, PLAN_DE_TEST.md, README.md
├── frontend/       pages HTML, CSS, JavaScript, Dockerfile (nginx)
├── e2e/            scénarios de bout en bout écrits par l'Agent E2E
├── docker-compose.yml
├── .env            mots de passe générés (non versionné)
└── .id_run
```

Pour la lancer :

```bash
cd output
docker compose up -d
cd ..
```

- Frontend : http://localhost:8080
- Documentation de l'API : http://localhost:8000/docs

Chaque application a son propre nom de projet Docker Compose (`name:` = identifiant du run), donc ses propres conteneurs et volumes.

Au lancement d'un nouveau run, l'ancien contenu de `output/` est déplacé dans `archives/<identifiant du run>/`.

Pour arrêter l'application : `docker compose down` dans `output/` (ajouter `-v` pour effacer aussi sa base de données).

## Tests

Les tests automatiques d'AutoDev simulent l'IA : ils sont rapides, gratuits et reproductibles.

```bash
docker compose run --rm --build autodev python -m pytest -q
```

Avec la couverture, hors Docker : `make test`.

L'intégration continue (GitHub Actions, `.github/workflows/ci.yml`) s'exécute à chaque push :

- les tests et la couverture ;
- l'absence de fichier `.env` versionné et de secret dans l'historique Git (gitleaks) ;
- la construction de l'image Docker d'AutoDev.

## Lancer sans Docker

```bash
python -m venv .venv
.venv\Scripts\Activate.ps1        # Windows (PowerShell)
source .venv/bin/activate         # Linux / macOS
pip install -r requirements.txt
python -m src.agent_form.app      # ou : make run
```

Utilisation directe en Python :

```python
from src.common.schemas import BesoinUtilisateur
from src.agent_orchestrateur.orchestrateur import executer_pipeline

besoin = BesoinUtilisateur(
    titre_projet="Gestion de taches",
    description="Application pour gerer ses taches personnelles",
    utilisateurs_cibles="Particuliers",
    fonctionnalites_cles=["creer un compte", "se connecter", "creer une tache"],
)
resultat = executer_pipeline(besoin)
```

## Bonnes pratiques et limites connues

- **Ne jamais reconstruire AutoDev (`up --build`) pendant un run** : le run est coupé. Si cela arrive, recharger la page puis cliquer sur **Relancer**.
- **Arrêter l'application générée** (`docker compose down` dans `output/`) avant un nouveau run : sinon les ports 8000 et 8080 sont occupés.
- **Windows** : ne laisser ni explorateur ni terminal ouvert dans `output/` au lancement d'un run, sinon l'archivage échoue.
- **Limite du compte Claude** : le run s'arrête (ARRÊTÉ (MACHINE)) et la file se met en pause ; une fois la limite levée, **Reprendre la file** continue là où le run s'était arrêté.
- **Remarques de sécurité** : Claude peut se tromper ; une remarque qui touche l'interprétation du besoin attend toujours la décision de l'utilisateur.
- Seul le dernier run (celui de `output/`) peut être rejoué à partir d'une étape.
- Pour effacer l'historique des runs : `make nettoyer-sauvegardes`.
