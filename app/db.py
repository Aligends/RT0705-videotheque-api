"""Accès à la base MongoDB : les données sont des documents BSON.

Un seul client par processus : il gère lui-même un groupe de connexions,
partagé par les requêtes. Les valeurs reçues des clients ne sont jamais
interprétées comme des opérateurs : elles sont contrôlées (types, liste
blanche des champs) avant d'être placées dans un filtre ou un document.
"""
from datetime import datetime, timezone

from flask import current_app
from pymongo import MongoClient, ReturnDocument
from pymongo.collation import Collation

# Comparaison des textes à la française : la casse est ignorée, les accents
# comptent (« drame » = « Drame », mais « Comedie » ≠ « Comédie »).
FRANCAIS = Collation(locale="fr", strength=2)


def init_app(app):
    """Crée le client MongoDB de l'application.

    Il ne se connecte qu'à la première opération (connect=False) : chaque
    processus de gunicorn ouvre ses propres connexions. Une opération qui
    dépasse DELAI_BASE_MS millisecondes est interrompue (réponse 503).
    """
    delai = app.config["DELAI_BASE_MS"]
    app.extensions["mongo"] = MongoClient(
        app.config["DATABASE_URL"], connect=False, appname="videotheque-api",
        tz_aware=True, tzinfo=timezone.utc,
        timeoutMS=delai, serverSelectionTimeoutMS=delai, connectTimeoutMS=delai,
    )


def get_db():
    """Base de l'application, nommée dans DATABASE_URL (mongodb://…/videotheque)."""
    return current_app.extensions["mongo"].get_default_database()


def prochain_id(compteur, nombre=1):
    """Réserve ``nombre`` identifiants entiers consécutifs et renvoie le premier.

    Les documents gardent des identifiants entiers, comme les URL de l'API
    (/films/12), tirés d'un compteur par collection. L'incrément ($inc) est
    atomique : deux requêtes simultanées n'obtiennent jamais le même numéro.
    """
    document = get_db().compteurs.find_one_and_update(
        {"_id": compteur}, {"$inc": {"seq": nombre}},
        upsert=True, return_document=ReturnDocument.AFTER)
    return document["seq"] - nombre + 1


def maintenant():
    """Date et heure UTC, arrondies à la milliseconde comme les dates BSON."""
    instant = datetime.now(timezone.utc)
    return instant.replace(microsecond=instant.microsecond // 1000 * 1000)
