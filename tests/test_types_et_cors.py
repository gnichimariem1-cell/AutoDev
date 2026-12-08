"""Types des donnees (QA Backend, partie 11) et CORS (Securite, partie 12) : controles sans IA."""
from src.agent_qa.types_donnees import controler_types
from src.agent_securite.cors import controler_cors

MODELES_OK = '''from sqlalchemy import Column, DateTime, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column


class Salle(Base):
    id = Column(Integer, primary_key=True)
    nom = Column(String(80), nullable=False)
    tarif = Column(Numeric(10, 2))
    debut: Mapped[datetime] = mapped_column(DateTime(timezone=True))
'''

MODELES_FAUTIFS = '''from sqlalchemy import Column, DateTime, Float, Integer


class Salle(Base):
    id = Column(Integer, primary_key=True)
    tarif = Column("tarif_horaire", Float)
    note = Column(Float)
    debut = Column(DateTime)
'''


def _ecrire(dossier, fichiers):
    for chemin, texte in fichiers.items():
        f = dossier / chemin
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(texte, encoding="utf-8")


def test_types_corrects(tmp_path):
    _ecrire(tmp_path, {"app/salles/models.py": MODELES_OK})
    controle, avertissements = controler_types(str(tmp_path))
    assert controle.resultat == "ok" and avertissements == []
    assert controle.detail == "4 colonne(s) lue(s), montants en Numeric et dates avec fuseau"


def test_montant_en_float_et_date_sans_fuseau_signales(tmp_path):
    _ecrire(tmp_path, {"app/salles/models.py": MODELES_FAUTIFS, "tests/test_x.py": MODELES_FAUTIFS})
    controle, avertissements = controler_types(str(tmp_path))
    assert controle.resultat == "avertissement" and controle.si_echec == ""
    assert "app/salles/models.py ligne 6 : tarif en Float (utiliser Numeric)" in controle.detail
    assert "ligne 8 : debut en DateTime sans fuseau (timezone=True)" in controle.detail
    assert len(avertissements) == 2  # « note » n'est pas un montant ; les tests ne sont pas lus


def test_cors_ouvert_avec_identifiants_bloque(tmp_path):
    _ecrire(tmp_path, {"app/main.py": 'app.add_middleware(CORSMiddleware, allow_origins=["*"], '
                                      'allow_credentials=True, allow_methods=["*"])\n'})
    bloquants, avertissements, trouve = controler_cors(str(tmp_path))
    assert trouve and avertissements == []
    assert bloquants == ['app/main.py ligne 1 : allow_origins=["*"] avec allow_credentials=True']


def test_cors_ouvert_sans_identifiants_signale_et_cors_limite_ok(tmp_path):
    _ecrire(tmp_path, {"app/main.py": 'app.add_middleware(CORSMiddleware, allow_origins=["*"])\n',
                       "app/autre.py": 'app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8080"], '
                                       'allow_credentials=True)\n'})
    bloquants, avertissements, trouve = controler_cors(str(tmp_path))
    assert trouve and bloquants == [] and len(avertissements) == 1 and "app/main.py" in avertissements[0]
