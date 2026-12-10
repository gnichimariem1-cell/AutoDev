import json
from unittest.mock import MagicMock, patch

import pytest

from src.common import consommation
from src.common.consommation import consommation_du_run, executer_claude, pendant


def _limites(cinq_heures, semaine, reset_5h=1000):
    return {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
        "five_hour": {"utilization": cinq_heures, "resetsAt": reset_5h, "status": "allowed"},
        "seven_day": {"utilization": semaine, "resetsAt": 9000, "status": "allowed"}}}}


def _reponse_json(texte="OK", entree=10, sortie=20, cache_ecrit=300, cache_lu=4000, cout=0.05, limites=None):
    """Sortie de `claude -p --output-format stream-json --verbose` : une ligne JSON par evenement."""
    lignes = [{"type": "system", "subtype": "init"}, {"type": "assistant", "message": {}}]
    if limites:
        lignes.append(limites)
    lignes.append({
        "type": "result", "result": texte, "is_error": False, "total_cost_usd": cout, "duration_ms": 1200,
        "usage": {"input_tokens": entree, "output_tokens": sortie,
                  "cache_creation_input_tokens": cache_ecrit, "cache_read_input_tokens": cache_lu},
        "modelUsage": {"claude-opus-5-5": {}},
    })
    return MagicMock(returncode=0, stderr="", stdout="\n".join(json.dumps(ligne) for ligne in lignes))


@pytest.fixture(autouse=True)
def _dossier_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(consommation, "DOSSIER_TOKENS", tmp_path / "tokens")


@patch("subprocess.run")
def test_demande_la_sortie_json_et_rend_le_texte(mock_run):
    mock_run.return_value = _reponse_json('{"a": 1}')
    resultat = executer_claude(["claude", "-p", "--allowedTools", "Write"], input="x", text=True)
    assert mock_run.call_args.args[0] == ["claude", "-p", "--allowedTools", "Write",
                                              "--output-format", "stream-json", "--verbose"]
    assert mock_run.call_args.kwargs["input"] == "x"
    assert resultat.stdout == '{"a": 1}'


@patch("subprocess.run")
def test_compte_par_run_et_par_etape(mock_run):
    mock_run.return_value = _reponse_json()
    with pendant("run-1", "developer"):
        executer_claude(["claude", "-p"])
        executer_claude(["claude", "-p"])
    with pendant("run-1", "correction_backend"):
        executer_claude(["claude", "-p"])
    with pendant("run-2", "po"):
        executer_claude(["claude", "-p"])

    conso = consommation_du_run("run-1")
    assert conso["appels"] == 3
    assert conso["total"]["tokens"] == 3 * 4330
    assert conso["total"]["sortie"] == 60
    assert conso["total"]["cout_usd"] == pytest.approx(0.15)
    assert conso["par_etape"]["developer"]["tokens"] == 2 * 4330
    assert conso["par_etape"]["correction_backend"]["entree"] == 10
    assert consommation_du_run("run-2")["appels"] == 1


@patch("subprocess.run")
def test_hors_run_rien_n_est_compte(mock_run):
    mock_run.return_value = _reponse_json()
    executer_claude(["claude", "-p"])
    with pendant("", "po"):
        executer_claude(["claude", "-p"])
    assert not consommation._run_courant.get()
    assert not (consommation.DOSSIER_TOKENS).exists()


@patch("subprocess.run")
def test_sortie_brute_rendue_telle_quelle(mock_run):
    """Message d'erreur en texte (ex. limite atteinte) : rendu sans changement, rien n'est compte."""
    mock_run.return_value = MagicMock(returncode=1, stdout="You've hit your 5-hour limit", stderr="")
    with pendant("run-1", "po"):
        resultat = executer_claude(["claude", "-p"])
    assert resultat.stdout == "You've hit your 5-hour limit"
    assert consommation_du_run("run-1") == {}


@patch("subprocess.run")
def test_json_qui_n_est_pas_la_reponse_de_claude_code(mock_run):
    mock_run.return_value = MagicMock(returncode=0, stdout='{"user_stories": []}', stderr="")
    with pendant("run-1", "po"):
        assert executer_claude(["claude", "-p"]).stdout == '{"user_stories": []}'
    assert consommation_du_run("run-1") == {}


@patch("subprocess.run")
def test_erreur_de_claude_en_json_garde_le_code_retour(mock_run):
    reponse = _reponse_json("Credit balance is too low")
    reponse.returncode = 1
    mock_run.return_value = reponse
    with pendant("run-1", "architect"):
        resultat = executer_claude(["claude", "-p"])
    assert resultat.returncode == 1 and resultat.stdout == "Credit balance is too low"
    assert consommation_du_run("run-1")["appels"] == 1


def test_run_inconnu():
    assert consommation_du_run("inexistant") == {}
    assert consommation_du_run("") == {}


@patch("subprocess.run")
def test_le_noeud_protege_compte_pour_son_etape(mock_run):
    from src.agent_orchestrateur.noeuds import _proteger
    mock_run.return_value = _reponse_json()

    @_proteger("architect")
    def noeud(etat):
        executer_claude(["claude", "-p"])
        return {}

    noeud({"id_run": "run-3"})
    assert list(consommation_du_run("run-3")["par_etape"]) == ["architect"]


@patch("subprocess.run")
def test_cartes_de_l_interface(mock_run):
    from src.agent_form import app
    mock_run.return_value = _reponse_json()
    with pendant("run-4", "developer"):
        executer_claude(["claude", "-p"])
    with pendant("run-4", "correction_backend"):
        executer_claude(["claude", "-p"])
    cartes = app.tokens_par_carte({"id_run": "run-4"})
    assert cartes["Developer"]["tokens"] == 2 * 4330
    valeur, libelle, detail = app._tuile_tokens({"id_run": "run-4"})
    assert valeur == "8,7 k" and "0,10 $" in libelle and "sortie 40" in detail
    assert app._tuile_tokens({"id_run": "autre"})[0] == "—"


@patch("subprocess.run")
def test_part_des_limites_du_compte(mock_run):
    mock_run.side_effect = [_reponse_json(limites=_limites(0.19, 0.10)),
                            _reponse_json(),  # appel sans releve
                            _reponse_json(limites=_limites(0.25, 0.12))]
    with pendant("run-5", "developer"):
        for _ in range(3):
            executer_claude(["claude", "-p"])
    limites = consommation_du_run("run-5")["limites"]
    assert limites["five_hour"]["part"] == pytest.approx(0.06)
    assert limites["five_hour"]["actuel"] == 0.25
    assert limites["seven_day"]["part"] == pytest.approx(0.02)


def test_fenetre_remise_a_zero_pendant_le_run():
    from src.common.consommation import part_des_limites
    releves = [{"five_hour": {"utilisation": 0.90, "reset": 1000}},
               {"five_hour": {"utilisation": 0.97, "reset": 1000}},
               {"five_hour": {"utilisation": 0.04, "reset": 19000}}]
    assert part_des_limites(releves)["five_hour"]["part"] == pytest.approx(0.11)


@patch("subprocess.run")
def test_tuile_des_limites(mock_run):
    from src.agent_form import app
    mock_run.side_effect = [_reponse_json(limites=_limites(0.19, 0.10)), _reponse_json(limites=_limites(0.31, 0.13))]
    with pendant("run-6", "po"):
        executer_claude(["claude", "-p"])
        executer_claude(["claude", "-p"])
    [(valeur, libelle, detail)] = app._tuile_limites({"id_run": "run-6"})
    assert valeur == "≈ 12 %"
    assert libelle == "de la limite 5 h du compte · 3 % semaine"
    assert "5 h : 31 % utilisé" in detail


@patch("subprocess.run")
def test_pas_de_case_sans_releve(mock_run):
    """Cle d'API : Claude Code ne donne pas de releve des limites, la case n'apparait pas."""
    from src.agent_form import app
    mock_run.return_value = _reponse_json()
    with pendant("run-7", "po"):
        executer_claude(["claude", "-p"])
    assert app._tuile_limites({"id_run": "run-7"}) == []
