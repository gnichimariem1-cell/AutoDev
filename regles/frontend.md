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

- **Ne lance aucun serveur ni programme en arriere-plan (python -m http.server, npm run dev, uvicorn, `&`, nohup) : pour verifier une page, lis le fichier ; la Validation Docker et les Tests E2E demarrent l'application eux-memes.**
  Pourquoi : un serveur oublié tourne dans le conteneur d'AutoDev et prend un port dont les Tests E2E ont besoin.
  Origine : issue #8, run Assistant AutoDev du 19/12/2026 (`python3 -m http.server 8080` laissé par le Frontend, Tests E2E en PLANTAGE).
  Contrôle : AutoDev arrête après chaque agent les programmes qu'il a laissés (src/common/processus.py).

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

## Standards GENIELab : frontend

- **Tous les appels a l'API sont dans js/api/, un fichier par domaine (ex : js/api/reservations.js). Les pages appellent ces fonctions, jamais fetch directement.**
  Pourquoi : l'adresse, les en-têtes et la gestion des erreurs de l'API sont au même endroit ; une route qui change se corrige une fois.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : le QA Frontend cherche fetch, axios et XMLHttpRequest hors de js/api/ ; au-delà, le fichier revient au Frontend.

- **Un fichier JavaScript par page (js/pages/salles.js) qui assemble les appels et l'affichage ; les composants d'affichage (js/composants/) recoivent des donnees et n'appellent pas l'API.**
  Pourquoi : une page se lit d'un coup ; un composant se réutilise sur une autre page.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Apres une creation, une modification ou une suppression, rafraichis la liste affichee, sans recharger la page.**
  Pourquoi : l'utilisateur voit tout de suite le résultat de son action.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : les Tests E2E (un scénario par action, écrit par l'Agent E2E).

- **Si l'utilisateur relance une recherche ou change de filtre, ignore la reponse de l'ancienne requete si elle arrive apres la nouvelle.**
  Pourquoi : sinon une réponse lente remplace la bonne liste par l'ancienne.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

## Standards GENIELab : interface et accessibilité

- **Mobile d'abord : chaque page a la balise <meta name="viewport" content="width=device-width, initial-scale=1">, le CSS de base vise le telephone et les @media (min-width: ...) adaptent les grands ecrans ; aucun debordement horizontal a 360 px.**
  Pourquoi : la plupart des utilisateurs ouvrent d'abord l'application sur un téléphone.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : le QA Frontend vérifie la balise viewport (bloquant) ; les Tests E2E ouvrent les pages à 360 px.

- **Un seul titre <h1> par page, et une action principale facile a reperer.**
  Pourquoi : le lecteur d'écran et l'œil trouvent tout de suite de quoi parle la page.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : le QA Frontend compte les <h1> de chaque page ; bloquant → Frontend.

- **Couleurs, polices et espacements dans des variables CSS (:root { --couleur-principale: ... }), pas ecrits a la main partout.**
  Pourquoi : le thème se change à un seul endroit, et les couleurs restent cohérentes.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : le QA Frontend signale les couleurs écrites hors de :root (avertissement).

- **Chaque liste et chaque formulaire montre ses etats : chargement, liste vide (« Aucune réservation »), erreur avec un moyen de reessayer, succes.**
  Pourquoi : un écran blanc ne dit pas si ça charge, si c'est vide ou si ça a planté.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : aucun pour l'instant (revue prévue avec l'Agent Revue de code).

- **Chaque message d'erreur est relie a son champ par aria-describedby ; le bouton d'envoi est desactive pendant l'envoi ; une suppression demande une confirmation.**
  Pourquoi : le lecteur d'écran lit l'erreur avec le champ ; pas de réservation créée deux fois ; pas de suppression par erreur.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : les Tests E2E (scénarios écrits par l'Agent E2E).

- **Accessibilite WCAG 2.2 AA : navigation au clavier, focus visible (jamais outline: none sans style :focus-visible), contraste 4,5:1 pour le texte, cibles d'au moins 44 px, @media (prefers-reduced-motion: reduce) pour les animations.**
  Pourquoi : l'application doit rester utilisable sans souris, avec une vue faible, ou sensible aux animations.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : le QA Frontend signale le focus supprimé et les animations sans mouvement réduit (avertissements) ; contraste et clavier : revue humaine.
