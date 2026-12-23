import json
from unittest.mock import patch, MagicMock

from src.agent_po.product_owner import generer_user_stories
from src.common.schemas import BesoinUtilisateur


def _reponse_claude(stories):
    return MagicMock(returncode=0, stdout=json.dumps({"user_stories": stories}), stderr="")


@patch("src.agent_po.product_owner.subprocess.run")
def test_generer_user_stories_lit_la_reponse_de_claude(mock_run):
    reponse = ('```json\n{"user_stories": [{"id": "US1", "titre": "Login utilisateur", '
               '"description": "En tant qu\'utilisateur je veux me connecter", '
               '"criteres_acceptation": ["formulaire valide", "erreur si mdp faux"], "priorite": "haute"}]}\n```')
    mock_run.return_value = MagicMock(returncode=0, stdout=reponse, stderr="")
    besoin = BesoinUtilisateur(titre_projet="x", description="y", utilisateurs_cibles="z",
                               fonctionnalites_cles=["login"])
    resultat = generer_user_stories(besoin)
    assert mock_run.call_count == 1
    assert len(resultat.user_stories) == 1
    assert resultat.user_stories[0].priorite == "haute"


@patch("src.agent_po.product_owner.subprocess.run")
def test_consigne_contient_les_regles_de_priorite(mock_run):
    mock_run.return_value = _reponse_claude([{"id": "US1", "titre": "t", "description": "d",
                                              "criteres_acceptation": ["c"], "priorite": "basse"}])
    besoin = BesoinUtilisateur(titre_projet="x", description="y", utilisateurs_cibles="z",
                               fonctionnalites_cles=["login", "historique", "supprimer"])
    generer_user_stories(besoin)
    prompt = mock_run.call_args.kwargs["input"]
    assert "MoSCoW" in prompt
    assert "ne peuvent pas toutes etre" in prompt


# --- Chaque fonctionnalite du formulaire doit avoir sa user story ---

def _story(id_, titre, description="d", priorite="haute"):
    return {"id": id_, "titre": titre, "description": description,
            "criteres_acceptation": ["c"], "priorite": priorite}


BESOIN_CHATBOT = BesoinUtilisateur(
    titre_projet="Chatbot", description="d", utilisateurs_cibles="equipe",
    fonctionnalites_cles=["se connecter", "se deconnecter", "poser une question"],
)

@patch("src.agent_po.product_owner.subprocess.run")
def test_fonctionnalite_oubliee_redemandee(mock_run):
    mock_run.side_effect = [
        _reponse_claude([_story("US1", "Se connecter"), _story("US2", "Poser une question")]),
        _reponse_claude([_story("US1", "Se connecter"), _story("US2", "Poser une question"),
                         _story("US3", "Se déconnecter", priorite="moyenne")]),
    ]
    sortie = generer_user_stories(BESOIN_CHATBOT)
    assert mock_run.call_count == 2
    assert "se deconnecter" in mock_run.call_args.kwargs["input"]
    assert [us.titre for us in sortie.user_stories][-1] == "Se déconnecter"


@patch("src.agent_po.product_owner.subprocess.run")
def test_fonctionnalite_toujours_oubliee_ajoutee_automatiquement(mock_run):
    oubli = [_story("US1", "Se connecter"), _story("US2", "Poser une question")]
    mock_run.side_effect = [_reponse_claude(oubli), _reponse_claude(oubli)]
    sortie = generer_user_stories(BESOIN_CHATBOT)
    derniere = sortie.user_stories[-1]
    assert derniere.id == "US3" and derniere.priorite == "moyenne"
    assert "se deconnecter" in derniere.description


@patch("src.agent_po.product_owner.subprocess.run")
def test_aucune_redemande_si_tout_est_couvert(mock_run):
    mock_run.return_value = _reponse_claude([
        _story("US1", "Connexion", "L'utilisateur se connecte avec son compte"),
        _story("US2", "Déconnexion", "L'utilisateur se déconnecte"),
        _story("US3", "Poser une question au chatbot"),
    ])
    generer_user_stories(BESOIN_CHATBOT)
    assert mock_run.call_count == 1


def test_fonctionnalite_fusionnee_est_couverte():
    from src.agent_po.product_owner import fonctionnalites_manquantes
    from src.common.schemas import SortiePO
    sortie = SortiePO.model_validate({"user_stories": [
        _story("US1", "Poser une question", "La premiere question cree une conversation")]})
    assert fonctionnalites_manquantes(["creer une conversation", "supprimer une conversation"], sortie) \
        == ["supprimer une conversation"]


# --- Reponse incomplete : synonymes compris, sinon un nouvel essai (Stock du labo) ---

BESOIN_STOCK = BesoinUtilisateur(titre_projet="Stock", description="d", utilisateurs_cibles="u",
                                 fonctionnalites_cles=["sortie de stock"])


def test_priorite_sous_un_autre_nom_ou_en_moscow():
    stories = [{"id": "US1", "titre": "Sortie de stock", "description": "d", "criteres_acceptation": ["c"],
                "moscow": "Must"},
               {"id": "US2", "titre": "Export", "description": "d", "criteres_acceptation": ["c"],
                "priorité": "Could have"},
               {"id": "US3", "titre": "Alerte", "description": "d", "criteres_acceptation": ["c"],
                "priority": "Medium"}]
    with patch("src.agent_po.product_owner.subprocess.run", return_value=_reponse_claude(stories)) as claude:
        sortie = generer_user_stories(BESOIN_STOCK)
    assert claude.call_count == 1
    assert [us.priorite for us in sortie.user_stories] == ["haute", "basse", "moyenne"]


def test_priorite_absente_redemandee_une_fois():
    sans = [{"id": "US1", "titre": "Sortie de stock", "description": "d", "criteres_acceptation": ["c"]}]
    avec = [dict(sans[0], priorite="haute")]
    with patch("src.agent_po.product_owner.subprocess.run",
               side_effect=[_reponse_claude(sans), _reponse_claude(avec)]) as claude:
        sortie = generer_user_stories(BESOIN_STOCK)
    assert claude.call_count == 2 and sortie.user_stories[0].priorite == "haute"
    deuxieme = claude.call_args_list[1].kwargs["input"]
    assert "user_stories.0.priorite : Field required" in deuxieme and "exactement les 5 champs" in deuxieme


def test_toujours_incomplete_apres_le_nouvel_essai():
    import pytest
    from src.agent_po.product_owner import ReponseInvalide
    sans = [{"id": "US1", "titre": "t", "description": "d", "criteres_acceptation": ["c"]}]
    with patch("src.agent_po.product_owner.subprocess.run",
               side_effect=[_reponse_claude(sans), _reponse_claude(sans)]) as claude, \
            pytest.raises(ReponseInvalide, match="priorite"):
        generer_user_stories(BESOIN_STOCK)
    assert claude.call_count == 2  # pas de boucle infinie


def test_erreur_du_moteur_pas_redemandee():
    """Limite du compte ou connexion : aucun nouvel essai, l'erreur remonte telle quelle."""
    import pytest
    limite = MagicMock(returncode=1, stdout="You've hit your 5-hour limit · resets 6:40pm (UTC)", stderr="")
    with patch("src.agent_po.product_owner.subprocess.run", return_value=limite) as claude, \
            pytest.raises(RuntimeError, match="5-hour limit"):
        generer_user_stories(BESOIN_STOCK)
    assert claude.call_count == 1


def _us(identifiant, titre):
    return {"id": identifiant, "titre": titre, "description": "d", "criteres_acceptation": ["c"], "priorite": "haute"}


@patch("src.agent_po.product_owner.subprocess.run")
def test_story_refusee_a_la_relecture_n_est_pas_rajoutee(mock_run):
    """Issue #9 : une fonctionnalite dont la story a ete refusee ne revient pas (ni demandee ni rajoutee)."""
    mock_run.return_value = _reponse_claude([_us("US1", "Se connecter"), _us("US3", "Reserver une salle")])
    besoin = BesoinUtilisateur(
        titre_projet="x", utilisateurs_cibles="z",
        description="Application de salles.\n\nPrecisions apres relecture des user stories : decisions de "
                    "l'utilisateur sur les user stories, a appliquer telles quelles :\n"
                    "- retirer la user story US2 (Rechercher une salle libre par date et nombre de places)",
        fonctionnalites_cles=["se connecter", "rechercher une salle libre par date et nombre de places",
                              "reserver une salle"])
    resultat = generer_user_stories(besoin)
    assert mock_run.call_count == 1
    assert [us.id for us in resultat.user_stories] == ["US1", "US3"]


@patch("src.agent_po.product_owner.subprocess.run")
def test_fonctionnalite_oubliee_est_rajoutee_avec_un_id_libre(mock_run):
    """Issue #9 : la story rajoutee en dernier recours prend le plus grand id + 1, jamais un id deja pris."""
    mock_run.return_value = _reponse_claude([_us("US1", "Se connecter"), _us("US3", "Reserver une salle")])
    besoin = BesoinUtilisateur(titre_projet="x", description="y", utilisateurs_cibles="z",
                               fonctionnalites_cles=["se connecter", "reserver une salle", "exporter en csv"])
    resultat = generer_user_stories(besoin)
    ids = [us.id for us in resultat.user_stories]
    assert ids == ["US1", "US3", "US4"] and len(set(ids)) == len(ids)
    assert resultat.user_stories[-1].titre == "Exporter en csv"
