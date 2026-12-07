from pydantic import BaseModel, Field
from typing import Literal

class BesoinUtilisateur(BaseModel):
    """Sortie du Formulaire utilisateur"""
    titre_projet: str
    description: str
    utilisateurs_cibles: str
    fonctionnalites_cles: list[str]
    structure_projet: str = ""
    # True : le Product Owner a juge la demande claire avant le lancement (ou l'utilisateur
    # a choisi un de ses scenarios) ; le pipeline ne la reverifie pas
    demande_verifiee: bool = False
    # Trace pour le rapport : demande d'origine et scenario choisi, vide sinon
    origine: str = ""
    # True : le run s'arrete apres le Product Owner pour faire relire les user stories
    relire_user_stories: bool = False
    # Ancienne experience sur l'ordre des tests (supprimee) : gardes seulement pour lire les
    # anciens runs ; le pipeline ecrit toujours les tests avant le code
    ordre_tests: Literal["avant", "apres", "sans"] = "avant"
    experience_de: str = ""
    # « Demander une modification » : run dont on repart (code, user stories...), ce qui doit
    # changer, et le numero de la modification (« Labo IA · modification 2 »)
    modification_de: str = ""
    demande_modification: str = ""
    numero_modification: int = 0

# Champs de BesoinUtilisateur propres a AutoDev, jamais envoyes aux agents
CHAMPS_SUIVI_BESOIN = {"demande_verifiee", "origine", "relire_user_stories", "ordre_tests", "experience_de",
                       "modification_de", "demande_modification", "numero_modification"}


class ScenarioDemande(BaseModel):
    """Une interpretation precise d'une demande ambigue, proposee par le Product Owner"""
    titre_projet: str
    description: str
    utilisateurs_cibles: str
    fonctionnalites_cles: list[str]
    difference: str = ""  # en une phrase : ce qui distingue ce scenario des autres
    nom_court: str = ""   # 2 a 4 mots qui le distinguent des autres (boutons du formulaire)

class AnalyseDemande(BaseModel):
    """Analyse de la demande par le Product Owner, avant le lancement du run"""
    clarte: Literal["claire", "ambigue", "vague"]
    manques: list[str] = []
    questions: list[str] = []
    scenarios: list[ScenarioDemande] = []

class UserStory(BaseModel):
    id: str
    titre: str
    description: str
    criteres_acceptation: list[str]
    priorite: Literal["haute", "moyenne", "basse"]

class QuestionPO(BaseModel):
    """Un choix que le Product Owner a fait seul, parce que la demande ne le precisait pas"""
    id: str
    user_stories: list[str] = []
    question: str
    options: list[str]
    choix: int = 0  # option appliquee dans les user stories actuelles


class SortiePO(BaseModel):
    """Sortie de l'Agent 2 (Product Owner)"""
    user_stories: list[UserStory]
    # Choix a faire confirmer par l'utilisateur pendant la relecture
    questions: list[QuestionPO] = []

class SortieArchitecte(BaseModel):
    """Sortie de l'Architect Agent"""
    stack_technique: list[str]
    structure_modules: list[str]
    justification: str

class CasDeTest(BaseModel):
    """Un cas du plan de test ecrit par le Test Agent"""
    id: str
    user_story: str
    scenario: str
    methode: str
    route: str
    # Un code HTTP (201), plusieurs codes possibles ("201/409"), ou rien ("-")
    code_attendu: int | str | None = None
    resultat_attendu: str
    priorite: str = "haute"

class SortieTestAgent(BaseModel):
    """Sortie du Test Agent : le plan de test et les fichiers de tests ecrits"""
    cas: list[CasDeTest]
    fichiers_tests: list[str] = []

class SortieDev(BaseModel):
    """Sortie de l'Agent 3 (Developer)"""
    fichiers_generes: list[str]
    resume_technique: str

class RapportQA(BaseModel):
    """Sortie de l'Agent 4 (QA)"""
    tests_passes: int
    tests_echoues: int
    couverture_pct: float
    succes: bool
    erreurs: list[str] = []
    # Controles du code apres pytest (ruff, bandit, architecture, user stories)
    avertissements: list[str] = []
    controles: list["ControleQA"] = []

class SortieFrontend(BaseModel):
    """Sortie de l'Agent Frontend"""
    fichiers_generes: list[str]
    resume_technique: str

class ControleQA(BaseModel):
    """Un controle du QA, sans IA : son resultat et son detail (tableau « Controles »)"""
    nom: str
    resultat: Literal["ok", "echec", "avertissement", "non verifie"]
    detail: str = ""
    si_echec: str = ""  # bloquant : agent qui corrige ; vide : seulement signale

class RapportQAFrontend(BaseModel):
    """Sortie de la verification QA du frontend"""
    fichiers_verifies: list[str]
    succes: bool
    erreurs: list[str] = []
    # Signales sans bloquer le run (ex : route d'API introuvable, Node absent)
    avertissements: list[str] = []
    controles: list[ControleQA] = []

class RemarqueSecurite(BaseModel):
    """Une remarque de la revue OWASP par Claude : signalee, l'utilisateur decide"""
    id: str = ""
    categorie: str
    confiance: Literal["forte", "moyenne", "faible"] = "moyenne"
    user_story: str = ""
    fichier: str
    ligne: int = 0
    probleme: str
    explication: str = ""
    proposition: str = ""
    decision: Literal["", "envoyee", "ignoree"] = ""  # vide : pas encore decidee
    note_decision: str = ""
    # Mode mixte : confiance forte ET contraire a une user story approuvee -> envoyee par l'orchestrateur
    auto: bool = False

class RapportSecurite(BaseModel):
    """Sortie de l'Agent Securite (controles sans IA, voir src/agent_securite/securite.py)"""
    succes: bool
    erreurs: list[str] = []
    avertissements: list[str] = []
    controles: list[ControleQA] = []
    # Problemes bloquants, par agent qui les corrige : {"Developer": [...], "Frontend": [...]}
    corrections: dict[str, list[str]] = {}
    # Revue OWASP par Claude : remarques signalees, jamais bloquantes
    remarques: list[RemarqueSecurite] = []
    # Remarques corrigees automatiquement aux essais precedents (gardees pour le rapport)
    corrigees_auto: list[RemarqueSecurite] = []

class SortieDockerization(BaseModel):
    """Sortie du Dockerization Agent"""
    fichiers_generes: list[str]
    resume_technique: str

class EtapeValidationDocker(BaseModel):
    """Une etape de la validation Docker (config, build, demarrage, services)"""
    nom: str
    succes: bool
    details: str = ""

class RapportValidationDocker(BaseModel):
    """Sortie du Docker Validation Agent"""
    docker_disponible: bool
    etapes: list[EtapeValidationDocker] = []
    succes: bool
    erreurs: list[str] = []
    # True si l'echec vient de la machine (ex : port deja occupe) et non de la
    # configuration generee : inutile alors de demander une correction a Claude.
    erreur_environnement: bool = False


class ScenarioE2E(BaseModel):
    """Un scenario ecrit par l'Agent E2E"""
    id: str
    type: str = "api"
    user_story: str = ""
    description: str = ""

class SortieAgentE2E(BaseModel):
    """Sortie de l'Agent E2E : les scenarios ecrits dans <output>/e2e/"""
    scenarios: list[ScenarioE2E] = []
    fichiers: list[str] = []
    active: bool = True  # False : E2E desactive ou Docker non joignable

class EchecE2E(BaseModel):
    """Un scenario E2E en echec"""
    id: str
    type: str = "api"
    test: str = ""
    message: str = ""
    # "application" ou "scenario" ; vide : deduite du message (voir agent_e2e.cause_de_l_echec)
    cause: str = ""

class CaptureE2E(BaseModel):
    """Preuves d'un scenario d'interface : capture de fin et video (chemins depuis la racine d'AutoDev)"""
    id: str
    image: str = ""
    video: str = ""
    etapes: list[str] = []  # captures aux etapes cles (fixture etape("nom")), dans l'ordre

class EssaiE2E(BaseModel):
    """Un essai des Tests E2E : resultat et scenarios en echec (message court, qui corrige)"""
    numero: int
    reussis: int = 0
    total: int = 0
    echecs: list[EchecE2E] = []  # message raccourci ; cause = "Agent E2E", "Developer" ou "Frontend"


class RapportE2E(BaseModel):
    """Resultat des scenarios E2E joues sur l'application demarree"""
    docker_disponible: bool
    succes: bool
    total: int = 0
    reussis: int = 0
    echecs: list[EchecE2E] = []
    erreurs: list[str] = []
    erreur_environnement: bool = False
    navigateur: bool = True  # False : Chromium absent, seuls les scenarios API ont ete lances
    # Scenarios ignores (pytest.skip) : ils n'ont rien verifie, le message donne la raison
    ignores: list[EchecE2E] = []
    # Captures et videos des scenarios d'interface (navigateur Chromium)
    captures: list[CaptureE2E] = []
    remarque: str = ""
    # Tous les essais de ce run, dans l'ordre (le dernier est ce rapport)
    essais: list[EssaiE2E] = []


RapportQA.model_rebuild()  # « ControleQA » est defini plus bas
