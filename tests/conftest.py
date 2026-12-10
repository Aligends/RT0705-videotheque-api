"""Tests de l'API sur une vraie base MongoDB.

La base désignée par DATABASE_URL_TEST doit avoir été préparée par la commande
« migrer » du dépôt de la base (collections, validateurs, index), et l'adresse
utiliser le compte d'administration : les tests vident aussi le journal, ce
que le compte de l'API ne peut pas faire. ATTENTION : les collections sont
vidées avant chaque test.
"""
import os

import pytest
from pymongo import MongoClient

from app import create_app

URL = os.environ.get("DATABASE_URL_TEST")
MOT_DE_PASSE = "correct-cheval-pile-42"
FILM = {"titre": "Alien", "annee": 1979, "realisateur": "Ridley Scott", "duree_min": 117,
        "support": "physique", "format": "DVD", "genres": ["Science-fiction", "Horreur"]}
COLLECTIONS = ("utilisateurs", "tentatives_connexion", "genres", "films", "journal")
_client = None


def nouvelle_app(**config):
    return create_app({"DATABASE_URL": URL, "TESTING": True, "SECRET_KEY": "c" * 32,
                       "INSCRIPTION": "ouverte", **config})


def base_de_test():
    """Accès direct à la base de test (préparation ou vérification)."""
    global _client
    if _client is None:
        _client = MongoClient(URL, tz_aware=True)
    return _client.get_default_database()


def vider(*collections):
    """Vide les collections (validateurs et index restent) et remet leurs identifiants à 1."""
    db = base_de_test()
    for nom in collections:
        db[nom].delete_many({})
    compteurs = [*collections, *(["prets"] if "films" in collections else [])]
    db.compteurs.delete_many({"_id": {"$in": compteurs}})


def creer_film(client, entetes, **champs):
    reponse = client.post("/api/v1/films", json={**FILM, **champs}, headers=entetes)
    assert reponse.status_code == 201, reponse.json
    return reponse.json["film"]


@pytest.fixture
def base():
    """Base de test vidée."""
    if not URL:
        pytest.skip("DATABASE_URL_TEST non définie")
    vider(*COLLECTIONS)


@pytest.fixture
def client(base):
    return nouvelle_app().test_client()


@pytest.fixture
def comptes(client):
    """Fabrique de comptes : renvoie les en-têtes d'authentification du compte créé."""
    def creer(nom, role="membre"):
        email = f"{nom.lower()}@exemple.fr"
        reponse = client.post("/api/v1/auth/inscription", json={
            "nom": nom, "email": email, "mot_de_passe": MOT_DE_PASSE})
        assert reponse.status_code == 201, reponse.json
        if role == "admin":
            base_de_test().utilisateurs.update_one({"email": email}, {"$set": {"role": "admin"}})
        return {"Authorization": "Bearer " + reponse.json["jeton"]}
    return creer


@pytest.fixture
def membre(comptes):
    return comptes("Membre")


@pytest.fixture
def autre(comptes):
    return comptes("Autre")


@pytest.fixture
def admin(comptes):
    return comptes("Admin", role="admin")
