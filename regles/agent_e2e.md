# Règles de l'Agent E2E

- **`pytest.skip` interdit (une variable manquante est une erreur, pas une raison d'ignorer), sauf si une regle depend vraiment de l'heure ou du jour (ex : moins de 24 h avant un rendez-vous) et qu'aucune donnee ne permet de la tester maintenant : donne alors la raison exacte.**
  Pourquoi : un scénario ignoré n'a rien vérifié ; il est affiché « non vérifié ».
  Origine : Cabinet médical, E15 (règle des 24 h) s'ignorait le vendredi après-midi.

- **httpx : un client deja utilise ne peut pas etre rouvert avec `with` (RuntimeError) ; une fonction utilitaire qui connecte un compte renvoie un client deja ouvert, utilise-le sans `with` puis ferme-le avec `.close()`.**
  Origine : Cabinet médical, le scénario E23 plantait sur cette erreur.

- **Utilise les libelles, roles et textes reellement presents dans les pages (get_by_label, get_by_role, get_by_text), apres avoir lu les fichiers HTML du frontend.**
  Pourquoi : un scénario qui devine un libellé échoue alors que l'application est juste.

- **Chaque regle metier de la demande a au moins un scenario qui verifie le refus (ex : chevauchement, role insuffisant).**
  Pourquoi : c'est là que les applications générées se trompent le plus.

- **Chaque page principale de l'application (connexion, tableau de bord, chaque liste ou formulaire, assistant...) a au moins un scenario d'interface.**
  Pourquoi : seuls les scénarios d'interface donnent une capture et une vidéo ; avec 3 à 6 parcours,
  la plupart des pages n'étaient jamais vues.
  Origine : GenieLab Hub, seulement 5 captures pour toute l'application.

- **Dans chaque scenario d'interface, appelle etape("nom_court") apres chaque action importante : page ouverte, formulaire rempli, apres le clic, resultat affiche (2 a 5 etapes par scenario). Ajoute la fixture etape aux parametres du test : def test_E21_connexion(page: Page, front_url, etape).**
- **Quand une etape prouve un resultat (message, ligne du tableau, classement, erreur), passe cet element en second argument : etape("stock_insuffisant", page.get_by_text("Stock insuffisant")). Il est amene a l'ecran avant la capture : l'image doit montrer ce que le nom annonce, pas le haut de la page.**
  Pourquoi : on suit le scénario image par image, sans regarder la vidéo ; en cas d'échec, on voit
  la dernière étape réussie.
  Origine : GenieLab Hub, une seule capture (la fin) par scénario.

- **N'affiche jamais un mot de passe dans un message d'assertion.**
- **Chaque user story a au moins un scenario d'interface, en plus des scenarios API ; plusieurs user stories peuvent partager une page, pas un scenario.**
  Pourquoi : une règle par page laisse des user stories vérifiées seulement par l'API, sans capture.
  Origine : GenieLab Hub, 9 scénarios d'interface pour 23 user stories.

- **Chaque refus est verifie deux fois : dans l'interface (bouton ou menu absent, page refusee) et par l'API (reponse 403 ou 404). Pour une ressource d'un autre role ou d'un autre perimetre, teste aussi l'ouverture par URL directe.**
  Pourquoi : un menu qui cache un lien ne protège rien si l'API reste ouverte.

- **Pour chaque formulaire, un scenario soumet les champs obligatoires vides et verifie le message d'erreur.**
  Pourquoi : les refus de saisie sont rarement testés et souvent absents.

- **Les donnees de test utilisent des noms accentues (ex : « Élise Marchand », « Anaïs Côté ») ; verifie qu'ils restent intacts apres rechargement de la page, et dans les exports s'il y en a.**
  Pourquoi : les accents cassés ne se voient qu'à l'écran ou dans un fichier exporté.
  Origine : plan manuel, STK-05.

- **Aucun scenario sans assertion sur le resultat attendu ; un scenario qui ne fait que naviguer ne compte pas.**

- **En tete du fichier de scenarios, ecris en commentaire un tableau de couverture : user story → scenarios API et interface.**
  Pourquoi : on voit d'un coup d'œil quelle user story n'est pas couverte.

## Donnees partagees entre scenarios

- **Quand un scenario fait plusieurs reservations ou rendez-vous a des dates differentes, calcule des dates DISTINCTES : ajouter N jours civils puis decaler au prochain jour ouvre peut donner deux fois le meme jour (samedi et dimanche tombent tous les deux sur le lundi). Fabrique la liste des dates en avancant d'un jour ouvre a chaque fois, et verifie que len(set(dates)) == len(dates).**
  Pourquoi : deux reservations au meme creneau sont refusees (409) quand le jour tire au hasard est un jeudi ou un vendredi : le scenario echoue une fois sur deux ou trois sans que l'application ait un defaut.
  Origine : FR-07 Réservation des salles, E08, echec le 20/12 et le 23/12.
  Controle : le tri des echecs des Tests E2E (un echec de ce genre revient a l'Agent E2E).

- **Les scenarios partagent la meme base : ne compte jamais les lignes d'une liste commune a tous les scenarios (validations en attente, liste d'attente, planning...) comme si elle ne contenait que ce que le scenario a cree. Verifie les lignes du scenario (par leur texte), ou, si tu dois vider la liste, repete le nettoyage jusqu'a ce qu'elle soit vide : refuser ou annuler un element peut en faire passer un autre en attente (liste d'attente).**
  Pourquoi : un nettoyage en une seule passe laisse les elements promus, et le scenario attend 4 lignes alors qu'il en voit 6.
  Origine : FR-07 Réservation des salles, demande de modification (liste d'attente), E25, echec aux 3 essais.
  Controle : le tri des echecs des Tests E2E (un echec de ce genre revient a l'Agent E2E).

## Standards GENIELab : frontend

- **Pour chaque action qui cree, modifie ou supprime, un scenario d'interface verifie que la liste affichee se met a jour sans recharger la page.**
  Pourquoi : c'est la seule façon de vérifier le rafraîchissement : il faut utiliser vraiment la page.
  Origine : standards de programmation GENIELab, partie 4.
  Contrôle : les Tests E2E exécutent ce scénario ; un échec revient au Frontend.

## Standards GENIELab : interface et accessibilité

- **Pour chaque page principale, un scenario l'ouvre a 360 px de large (page.set_viewport_size) et verifie qu'il n'y a pas de defilement horizontal (scrollWidth <= clientWidth).**
  Pourquoi : c'est la taille d'un petit téléphone, exigée par le standard.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : les Tests E2E ; un échec revient au Frontend.

- **Pour un formulaire qui cree un element, un scenario double-clique sur le bouton d'envoi et verifie qu'un seul element est cree ; pour une suppression, qu'une confirmation est demandee.**
  Pourquoi : un double clic ne doit jamais créer deux éléments, ni une suppression partir sans confirmation.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : les Tests E2E ; un échec revient au Frontend.

- **Le scenario des champs obligatoires vides verifie aussi que le message est relie au champ (attribut aria-describedby du champ = id du message).**
  Pourquoi : le message doit être lu avec le bon champ.
  Origine : standards de programmation GENIELab, partie 5.
  Contrôle : les Tests E2E ; un échec revient au Frontend.

## Acceptation par user story

- **Chaque scenario commence par une docstring dont la premiere ligne liste les criteres qu'il verifie, par exemple : """Criteres : US3-1, US3-2""". Le numero du critere est sa place dans la liste criteres_acceptation de la user story, a partir de 1. Chaque critere de chaque user story est verifie par au moins un scenario.**
  Pourquoi : les Tests E2E relient chaque critère au scénario qui le vérifie et donnent un verdict par user story ; un critère sans scénario est « non testé ».
  Origine : acceptation par user story, à la place de la vérification à la main.
  Contrôle : le verdict par user story des Tests E2E ; un critère non testé revient à l'Agent E2E.

## Bibliotheques des scenarios

- **N'importe que les bibliotheques installees : pytest, httpx, playwright, pypdf et la bibliotheque standard de Python. Importe-les en haut du fichier, sans try/except : une bibliotheque manquante ne doit jamais devenir une AssertionError.**
  Pourquoi : une AssertionError est comptée comme une erreur de l'application, et part au Developer ou au Frontend, qui ne peuvent pas la corriger ; une erreur d'import revient à l'Agent E2E.
  Origine : un run dont deux scénarios d'export PDF échouaient sur « pypdf absente », envoyés au Developer et au Frontend.
  Contrôle : le tri des échecs des Tests E2E (une erreur d'import revient à l'Agent E2E).
