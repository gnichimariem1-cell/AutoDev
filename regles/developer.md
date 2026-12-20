# Règles du Developer

- **Ne modifie PAS, ne supprime PAS et n'ajoute PAS de fichiers dans le dossier tests/.**
  Pourquoi : les tests appartiennent au Test Agent (TDD).
  Contrôle : AutoDev remet les tests d'origine avant chaque QA et signale toute modification.

- **Dans requirements.txt, des versions recentes sans faille connue : avant de finir, lance `pip-audit -r requirements.txt` s'il est installe et monte chaque bibliotheque signalee a la version corrigee.**
  Pourquoi : la Sécurité bloque sur une faille connue ; la corriger à la fin impose parfois un changement de version majeur, après que les tests ont été écrits.
  Origine : issue #10, run Réservation des salles du labo du 20/12/2026 (starlette 0.46.2, PyJWT 2.10.1, python-multipart 0.0.20 : une trentaine de failles).
  Contrôle : la Sécurité lance pip-audit (bloquant, renvoyé au Developer).

- **Adresses e-mail par defaut (compte administrateur, comptes de demonstration) : un domaine normal (ex : cabinet-medical.fr), jamais .local, .localhost, .test, .invalid ni .example.**
  Pourquoi : la validation des e-mails (EmailStr) les refuse et l'application planterait.
  Origine : Cabinet médical, la connexion de la secrétaire répondait 500. Trouvé par l'Agent E2E.

- **Si l'application appelle Claude par la commande claude -p : options --tools "" et --strict-mcp-config (aucun outil ni connecteur du compte), question envoyee sur l'entree standard, delai maximal, erreur 503 claire si la commande echoue ; jamais --allowedTools ni --dangerously-skip-permissions.**
  Pourquoi : sinon un utilisateur peut faire lire des fichiers (.env) au chatbot, ou utiliser les
  connecteurs du compte Claude (ex : Claude Docs).
  Origine : Assistant d'équipe, Claude Docs restait accessible au chatbot. Trouvé en test manuel.
  Contrôle : le QA Backend vérifie l'appel et renvoie l'erreur au Developer.

- **Ne lance aucun serveur ni programme en arriere-plan (python -m http.server, npm run dev, uvicorn, `&`, nohup) : pour verifier le code, lance les tests (pytest), qui s'arretent seuls ; la Validation Docker et les Tests E2E demarrent l'application eux-memes.**
  Pourquoi : un serveur oublié tourne dans le conteneur d'AutoDev et prend un port dont les Tests E2E ont besoin.
  Origine : issue #8, run Assistant AutoDev du 19/12/2026 (`python3 -m http.server 8080` laissé par le Frontend ; même risque pour le Developer, qui a aussi Bash, Tests E2E en PLANTAGE).
  Contrôle : AutoDev arrête après chaque agent les programmes qu'il a laissés (src/common/processus.py).

- **Aucun secret en dur dans le code : mots de passe, cles et adresses de base lus dans les variables d'environnement.**
  Pourquoi : le code part sur GitHub, le .env jamais.
- **Une cle ou un service externe absent (cle API, connecteur non configure) donne une erreur 503 qui nomme ce qui manque (ex : « Assistant indisponible : clé API non configurée ») ; ne remplace jamais ce message par un message generique.**
  Pourquoi : « réessayez plus tard » cache la cause ; l'administrateur attend au lieu de configurer la clé.
  Origine : GenieLab Hub, E16, le message précis est devenu « réessayez plus tard » pendant la correction.

- **Si un test echoue seulement parce qu'une cle ou un service externe manque dans l'environnement, ne modifie pas le code pour le faire passer : le code est juste, c'est la configuration qui manque.**
  Pourquoi : aucune modification du code ne crée une clé ; chaque essai est payé pour rien.
  Origine : GenieLab Hub, E16 et E29, 6 corrections inutiles sur 3 essais.

- **Les messages affiches a l'utilisateur sont ecrits en francais correct, avec les accents.**
  Origine : GenieLab Hub, « cle non configuree », « Demo : evenement ajoute a Outlook ».
  - **Pendant une correction des Tests E2E, n'ajoute aucune nouvelle dependance externe (commande comme claude, service, paquet systeme).**
  Pourquoi : la Dockerization et la Validation Docker ne sont pas rejouées ; la dépendance manquerait dans l'image.
  Origine : GenieLab Hub, plan B claude -p ajouté pendant la correction d'E16, absent de l'image.

## Standards GENIELab : réutilisation et qualité du code

- **Avant d'ecrire une fonction, reutilise ce qui existe : le code du projet, la bibliotheque standard de Python, les dependances deja installees. N'ajoute une dependance que si rien d'existant ne convient.**
  Pourquoi : un code en double se corrige deux fois ; chaque dépendance ajoutée est un risque de plus.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : une dépendance ajoutée passe par pip-audit (Sécurité) ; le reste attend la revue prévue.

- **Une seule responsabilite par fichier, classe et fonction. Fonctions courtes, retours anticipes plutot que des if imbriques, noms complets avec l'unite si besoin (duree_minutes).**
  Pourquoi : un code qui fait une seule chose se lit, se teste et se corrige plus vite.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Pas de valeur magique : les nombres et textes qui ont un sens vont dans des constantes en MAJUSCULES (LONGUEUR_MAX_NOM = 50).**
  Pourquoi : le sens de la valeur est écrit, et elle se change à un seul endroit.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **500 lignes au plus par fichier, lignes vides et commentaires compris. Au-dela, decoupe par responsabilite, sans fichier vide ni fonction artificielle.**
  Pourquoi : un fichier trop long mélange plusieurs responsabilités.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : le QA Backend compte les lignes ; au-delà de 500, le fichier revient au Developer.

- **Ne reformate pas et ne modifie pas du code sans rapport avec la tache, surtout pendant une correction.**
  Pourquoi : une correction doit rester petite et facile à relire.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

## Standards GENIELab : architecture et contrats

- **Un domaine n'importe d'un autre domaine que son service.py ou son schemas.py, jamais son models.py ni un autre fichier interne.**
  Pourquoi : le domaine appelé peut changer son intérieur sans casser les autres, tant que son contrat reste le même.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : le QA Backend lit les import ; une frontière franchie revient au Developer.
  Exemple : la dependance de l'utilisateur connecte (get_utilisateur_courant) va dans app/core/securite.py, pas dans app/utilisateurs/ ; garde le chemin annonce par l'Architect.

- **Aucun import circulaire (A importe B qui importe A).**
  Pourquoi : l'application peut refuser de démarrer, et le code devient impossible à découper.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : le QA Backend lit les import ; un import circulaire revient au Developer.

- **Un type (schema, modele) est defini a un seul endroit ; ailleurs on l'importe, on ne le recopie pas.**
  Pourquoi : deux copies d'un même type finissent toujours par diverger.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Avant de changer une fonction d'un service.py, adapte tous les domaines qui l'appellent.**
  Pourquoi : un contrat modifié d'un seul côté casse les autres domaines.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : les tests pytest le montrent s'ils échouent ; le reste attend la revue prévue.

## Standards GENIELab : backend

- **Une route (routes.py) ne fait que le transport : elle recoit la requete, appelle le service et renvoie la reponse. Les regles metier et les acces a la base vont dans service.py.**
  Pourquoi : une règle métier dans une route ne peut pas être réutilisée ni testée seule.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : le QA Backend lit les fichiers de routes ; une requête à la base écrite dans une route revient au Developer.

- **Schemas d'entree et de sortie separes quand ils different (ex : ReservationCreation et ReservationLecture), dans le schemas.py du domaine.**
  Pourquoi : on n'expose pas par erreur un champ interne (mot de passe, identifiant technique) dans une réponse.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **La session de base de donnees arrive par Depends(get_db). Une route ne cree jamais sa propre connexion (SessionLocal(), create_engine) ; pas de variable globale modifiable.**
  Pourquoi : une connexion créée dans chaque route n'est jamais fermée proprement et ne peut pas être remplacée dans les tests.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : le QA Backend lit les fichiers de routes ; une connexion créée dans une route revient au Developer.

- **La configuration est lue a un seul endroit, app/core/config.py ; la gestion des erreurs et les middlewares sont dans app/core/.**
  Pourquoi : une variable d'environnement lue à dix endroits ne se change pas en un seul.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : le QA Backend signale un os.getenv lu ailleurs que dans app/core/ (avertissement).

## Standards GENIELab : Python, commentaires et erreurs

- **Nommage Python : fichiers, fonctions et variables en snake_case, classes en PascalCase, constantes en MAJUSCULES ; noms complets.**
  Pourquoi : tout le monde lit le code de la même façon.
  Origine : standards de programmation GENIELab, partie 8.
  Contrôle : le QA Backend avec ruff (famille N) ; signalé.

- **Une docstring dans chaque classe et chaque fonction publique : role, parametres, valeur retournee, erreurs utiles.**
  Pourquoi : l'appelant sait ce que fait la fonction sans lire son code.
  Origine : standards de programmation GENIELab, partie 8.
  Contrôle : le QA Backend avec ruff (D101, D102, D103) signale les docstrings absentes ; leur contenu : revue.

- **4 espaces d'indentation, 120 caracteres au plus par ligne, PEP 8 pour le reste.**
  Pourquoi : un code au même format se relit et se compare plus facilement.
  Origine : standards de programmation GENIELab, partie 8.
  Contrôle : le QA Backend avec ruff (E501, W191) ; signalé.

- **Pas de code mort laisse en commentaire (Git garde l'historique) ; un TODO renvoie a un ticket.**
  Pourquoi : un vieux code commenté trompe le lecteur ; un TODO sans ticket est oublié.
  Origine : standards de programmation GENIELab, partie 9.
  Contrôle : le QA Backend avec ruff (ERA001, TD003) ; signalé.

- **Jamais d'except vide ni d'except: pass : une erreur attendue est traitee, sinon elle remonte ; ne jamais transformer un echec en succes.**
  Pourquoi : une erreur cachée devient un bug introuvable.
  Origine : standards de programmation GENIELab, partie 10.
  Contrôle : le QA Backend avec ruff (E722, S110, S112) ; bloquant → Developer.

- **Chaque appel externe (requests, httpx) a un delai maximal (timeout=...) ; les journaux passent par logging, pas par print.**
  Pourquoi : sans délai, une application peut rester bloquée pour toujours sur un service qui ne répond pas.
  Origine : standards de programmation GENIELab, partie 10.
  Contrôle : le QA Backend avec ruff (S113 bloquant → Developer, T201 signalé).

## Standards GENIELab : données, sécurité et tests

- **Chaque table a une cle primaire ; unicite, champs obligatoires (nullable=False) et cles etrangeres (avec ondelete) suivent les regles metier ; une contrainte en base complete la validation de l'application.**
  Pourquoi : une règle seulement vérifiée par le code peut être contournée ; la base la garantit.
  Origine : standards de programmation GENIELab, partie 11.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Types adaptes : Numeric pour les montants (jamais Float), DateTime(timezone=True) pour les dates et heures.**
  Pourquoi : un Float arrondit les montants ; une heure sans fuseau devient fausse au changement d'heure.
  Origine : standards de programmation GENIELab, partie 11.
  Contrôle : le QA Backend signale un montant en Float et une date sans fuseau (avertissement).

- **Une verification suivie d'une ecriture (ex : creneau libre puis reservation) se fait dans une seule transaction, avec une contrainte en base si possible.**
  Pourquoi : deux réservations envoyées en même temps ne doivent pas passer toutes les deux.
  Origine : standards de programmation GENIELab, partie 11.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **CORS limite aux origines autorisees : jamais allow_origins=["*"] avec allow_credentials=True ; routes de test ou de debug desactivees en production.**
  Pourquoi : une API ouverte à tous les sites avec les cookies de l'utilisateur permet de voler sa session.
  Origine : standards de programmation GENIELab, partie 12.
  Contrôle : la Sécurité : « CORS limité » ; "*" avec allow_credentials=True revient au Developer, "*" seul est signalé.
