# Règles du Frontend

- **Chaque champ de formulaire a un <label for="..."> relie a son id, et chaque bouton un texte visible.**
  Pourquoi : les utilisateurs (et les scénarios de l'Agent E2E, qui cherchent les champs par leur libellé)
  doivent pouvoir trouver chaque élément.

- **Les messages d'erreur et de succes sont visibles dans la page (role="alert" pour une erreur, role="status" pour un succes), jamais seulement dans la console.**
  Pourquoi : un refus de l'API doit être compris par l'utilisateur.

- **Le texte venant de l'API ou d'une IA est affiche comme du texte (textContent), jamais interprete comme du HTML ; pas de Markdown brut affiche.**
  Pourquoi : sécurité (injection de HTML) et lisibilité.
  Origine : Assistant AutoDev, les réponses s'affichaient en Markdown brut.

- **L'adresse de l'API est definie a un seul endroit du JavaScript.**
  Pourquoi : elle change selon l'endroit où l'application est lancée.

- **Ne cree ni Dockerfile ni configuration de serveur : c'est le travail de la Dockerization.**

## Standards GENIELab : réutilisation et qualité du code

- **Avant d'ecrire une fonction, reutilise ce qui existe : le code du projet, la bibliotheque standard du navigateur, les dependances deja installees. N'ajoute une dependance que si rien d'existant ne convient.**
  Pourquoi : un code en double se corrige deux fois ; chaque dépendance ajoutée est un risque de plus.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : une dépendance ajoutée passe par la Sécurité ; le reste attend la revue prévue.

- **Une seule responsabilite par fichier, classe et fonction. Fonctions courtes, retours anticipes plutot que des if imbriques, noms complets avec l'unite si besoin (dureeMinutes).**
  Pourquoi : un code qui fait une seule chose se lit, se teste et se corrige plus vite.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Pas de valeur magique : les nombres et textes qui ont un sens vont dans des constantes en MAJUSCULES, en haut du fichier JavaScript.**
  Pourquoi : le sens de la valeur est écrit, et elle se change à un seul endroit.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **500 lignes au plus par fichier (HTML, CSS, JavaScript), lignes vides et commentaires compris. Au-dela, decoupe par page ou par fonctionnalite.**
  Pourquoi : un fichier trop long mélange plusieurs responsabilités.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : le QA Frontend compte les lignes ; au-delà de 500, le fichier revient au Frontend.

- **Ne reformate pas et ne modifie pas du code sans rapport avec la tache, surtout pendant une correction.**
  Pourquoi : une correction doit rester petite et facile à relire.
  Origine : standards de programmation GENIELab, partie 1.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).
