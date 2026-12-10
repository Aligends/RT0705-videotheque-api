"""Ressource « genres ».

Chaque film porte le nom de ses genres (tableau « genres ») ; la collection
« genres » en garde la liste, avec un nom unique sans tenir compte de la casse.
"""
from flask import Blueprint
from pymongo.errors import DuplicateKeyError

from .audit import journaliser
from .auth import admin_requis, connexion_requise
from .db import FRANCAIS, get_db, prochain_id
from .erreurs import ErreurAPI, corps_json
from .validation import Validateur

bp = Blueprint("genres", __name__)


@bp.get("/genres")
def lister_genres():
    db = get_db()
    nb_films = {groupe["_id"]: groupe["n"] for groupe in db.films.aggregate([
        {"$unwind": "$genres"}, {"$group": {"_id": "$genres", "n": {"$sum": 1}}}])}
    genres = db.genres.find({}, sort=[("nom", 1)], collation=FRANCAIS)
    return {"genres": [{"id": genre["_id"], "nom": genre["nom"], "nb_films": nb_films.get(genre["nom"], 0)}
                       for genre in genres]}


@bp.post("/genres")
@connexion_requise
def creer_genre():
    v = Validateur(corps_json(), ("nom",))
    nom = v.texte("nom", 50, obligatoire=True)
    v.verifier()
    genre = {"_id": prochain_id("genres"), "nom": nom}
    try:
        get_db().genres.insert_one(genre)
    except DuplicateKeyError:       # index unique, casse ignorée
        raise ErreurAPI(409, "Ce genre existe déjà.") from None
    journaliser("genre_cree", cible=nom)
    return {"genre": {"id": genre["_id"], "nom": nom, "nb_films": 0}}, 201


@bp.delete("/genres/<int:genre_id>")
@admin_requis
def supprimer_genre(genre_id):
    """Supprime le genre et le retire des films, qui sont conservés."""
    db = get_db()
    genre = db.genres.find_one_and_delete({"_id": genre_id})
    if genre is None:
        raise ErreurAPI(404, f"Genre {genre_id} introuvable.")
    db.films.update_many({"genres": genre["nom"]}, {"$pull": {"genres": genre["nom"]}})
    journaliser("genre_supprime", cible=genre["nom"])
    return "", 204
