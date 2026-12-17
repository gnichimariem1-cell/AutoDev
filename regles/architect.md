# Règles de l'Architect

- **Ne genere AUCUN code : seulement la stack, les modules et une justification courte.**
  Pourquoi : le code est écrit plus tard par le Developer, qui doit faire passer les tests du Test Agent.

- **Les modules du frontend commencent par "frontend/" (ex : "frontend/index.html - accueil").**
  Pourquoi : le Frontend Agent ne reprend que les modules qui commencent par « frontend/ » ;
  les autres concernent le backend.

- **Un module par responsabilite (ex : authentification, chaque ressource metier, appel a l'IA, controle des requetes SQL).**
  Pourquoi : chaque règle métier a alors un endroit précis où être codée et testée.
  Origine : GenieLab Hub, le module sql_guard séparé a permis de tester chaque refus de requête.

## Standards GENIELab : architecture et contrats

- **Decoupe le backend par domaine metier : un dossier par domaine dans app/ (ex : app/reservations/, app/utilisateurs/), avec routes.py, service.py, schemas.py et models.py. Ce qui est vraiment partage (configuration, base de donnees, securite) va dans app/core/.**
  Pourquoi : chaque domaine a ses données et ses règles au même endroit ; on sait où chercher et qui en est responsable.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : le QA Backend vérifie que chaque fichier annoncé existe.

- **Pour chaque domaine, annonce son contrat : le fichier public service.py et ses fonctions principales (ex : "app/utilisateurs/service.py - contrat : trouver_utilisateur, creer_utilisateur").**
  Pourquoi : les autres domaines savent quelles fonctions ils ont le droit d'appeler.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Aucune dependance circulaire entre domaines : si deux domaines ont besoin l'un de l'autre, la partie commune va dans son propre domaine ou dans app/core/.**
  Pourquoi : A qui dépend de B qui dépend de A : on ne peut plus changer l'un sans casser l'autre.
  Origine : standards de programmation GENIELab, partie 2.
  Contrôle : le QA Backend lit les import ; un import circulaire revient au Developer.

## Standards GENIELab : backend

- **Annonce les fichiers partages dans app/core/ : config.py (configuration), db.py (connexion et get_db) et, si besoin, erreurs.py (gestion des erreurs).**
  Pourquoi : le Developer sait où mettre ce qui sert à tous les domaines.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : le QA Backend vérifie que chaque fichier annoncé existe.

- **Si des routes demandent un utilisateur connecte, annonce app/core/securite.py (hachage du mot de passe, jeton, et la dependance get_utilisateur_courant). Jamais de dependances.py dans un domaine.**
  Pourquoi : les routes de tous les domaines ont besoin de l'utilisateur connecté ; un domaine ne peut importer d'un autre que son service.py ou son schemas.py.
  Origine : standards de programmation GENIELab, partie 3.
  Contrôle : le QA Backend vérifie que chaque fichier annoncé existe.

## Standards GENIELab : frontend

- **Annonce le frontend par page et par domaine : frontend/js/pages/<page>.js pour chaque page, frontend/js/api/<domaine>.js pour chaque domaine du backend.**
  Pourquoi : le Frontend sait où ranger chaque fichier, comme le Developer pour le backend.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

## Standards GENIELab : données, sécurité et tests

- **Dans la justification, decris le modele de donnees : entites, relations, contraintes (unicite, non nul) et ce qui se passe a la suppression (cascade ou refus).**
  Pourquoi : on réfléchit aux données avant d'écrire le code, comme le demande le standard.
  Origine : standards de programmation GENIELab, partie 11.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).
