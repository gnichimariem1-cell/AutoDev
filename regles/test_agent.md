# Règles du Test Agent

- **Les tests sont ecrits AVANT le code (TDD), d'apres les user stories et leurs criteres d'acceptation.**
  Pourquoi : celui qui écrit le code ne doit pas écrire ce qui le juge.
  Contrôle : AutoDev garde une copie des tests et la remet si un autre agent les modifie.

- **Pour chaque user story : au moins un cas nominal et un cas d'erreur (donnees invalides 422, ressource inexistante 404, sans authentification 401, role insuffisant 403).**
  Pourquoi : les bugs se cachent surtout dans les refus.

- **Chaque regle metier de la demande a son propre cas de test (ex : chevauchement refuse, bug ferme non modifiable).**
  Origine : GenieLab Hub, les règles de réservation et de bugs ont chacune leur cas (T62, T80, T81).

- **Adresses e-mail des donnees de test avec un domaine normal (ex : equipe.fr), jamais .local.**
  Pourquoi : la validation des e-mails (EmailStr) refuse les domaines réservés.

- **N'utilise le TestClient que par ses methodes de requete (client.get, client.post, client.put, client.delete...) : ne modifie aucun de ses attributs (timeout, base_url...) et n'importe pas httpx dans les tests.**
  Pourquoi : la Sécurité impose des versions récentes des bibliothèques, et le client de test de Starlette 1.x ne repose plus sur httpx ; le Developer n'a pas le droit de corriger un test devenu incompatible, et le run finit en ECHEC.
  Origine : issue #10, run Réservation des salles du labo du 20/12/2026 (`client_test.timeout = httpx.Timeout(...)` dans conftest.py).
  Contrôle : après le Test Agent, AutoDev cherche httpx dans les tests et les lui renvoie une fois pour correction.

- **En revision, ne jamais rendre un test moins exigeant ni supprimer un cas du plan.**
  Pourquoi : la révision sert à corriger un test faux, pas à faire passer un code faux.

## Standards GENIELab : réutilisation et qualité du code

- **Reutilise les fixtures de conftest.py au lieu de recopier les memes donnees dans chaque test.**
  Pourquoi : des données de test en double divergent avec le temps.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Un fichier de tests par fonctionnalite, 500 lignes au plus.**
  Pourquoi : un fichier de tests trop long devient difficile à relire et à corriger.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : le QA Backend signale un fichier de tests de plus de 500 lignes (avertissement).

- **Noms de tests complets qui disent le comportement verifie (test_reservation_refusee_si_chevauchement).**
  Pourquoi : un test en échec doit dire tout de suite ce qui ne marche plus.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

## Standards GENIELab : backend

- **Range les tests par domaine : tests/reservations/, tests/utilisateurs/ ; un test qui traverse plusieurs domaines va dans tests/parcours/.**
  Pourquoi : on retrouve tout de suite les tests d'un domaine quand il change.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

## Standards GENIELab : Python, commentaires et erreurs

- **Nommage Python : fonctions et variables en snake_case, classes en PascalCase, constantes en MAJUSCULES ; 120 caracteres au plus par ligne.**
  Pourquoi : les tests se lisent comme le reste du code.
  Origine : standards de programmation GENIELab, partie 8.
  Contrôle : aucun (les tests appartiennent au Test Agent, le QA ne les analyse pas).

- **Un appel externe dans un test (requests, httpx) a toujours un delai maximal (timeout=...).**
  Pourquoi : un test ne doit jamais rester bloqué sur un service qui ne répond pas.
  Origine : standards de programmation GENIELab, partie 10.
  Contrôle : aucun (les tests appartiennent au Test Agent, le QA ne les analyse pas).

## Standards GENIELab : données, sécurité et tests

- **Chaque test suit Arrange-Act-Assert : preparer les donnees, faire une seule action, verifier le resultat.**
  Pourquoi : un test qui fait une seule chose dit tout de suite ce qui ne marche plus.
  Origine : standards de programmation GENIELab, partie 13.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Pour chaque ressource qui appartient a un utilisateur, un test verifie qu'un autre utilisateur ne peut ni la voir ni la modifier (403 ou 404).**
  Pourquoi : voir ses projets ne suffit pas : il faut voir seulement les siens.
  Origine : standards de programmation GENIELab, partie 13.
  Contrôle : les tests pytest, exécutés par le QA Backend.
