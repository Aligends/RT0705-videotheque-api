"""Ressource « avis » : chaque utilisateur indique les films qu'il a vus,
avec une note et un commentaire facultatifs.

Les avis sont rangés dans le document de leur film (tableau « avis ») ; le
validateur de la collection garantit un seul avis par personne et par film.
"""
from flask import Blueprint, g
from pymongo import ReturnDocument

from .audit import journaliser
from .auth import admin_requis, connexion_requise
from .db import get_db, maintenant
from .erreurs import ErreurAPI, corps_json
from .films import trouver_film
from .validation import Validateur

bp = Blueprint("avis", __name__)


@bp.get("/films/<int:film_id>/avis")
def lister_avis(film_id):
    """Avis de tous les utilisateurs sur le film, du plus récent au plus ancien."""
    trouver_film(film_id, {"_id": 1})
    avis = get_db().films.aggregate([
        {"$match": {"_id": film_id}},
        {"$unwind": "$avis"},
        {"$replaceWith": "$avis"},
        {"$lookup": {"from": "utilisateurs", "localField": "utilisateur_id", "foreignField": "_id",
                     "pipeline": [{"$project": {"nom": 1}}], "as": "auteur"}},
        {"$unwind": "$auteur"},
        {"$sort": {"date_avis": -1, "utilisateur_id": 1}},
    ])
    return {"avis": [{"utilisateur_id": a["utilisateur_id"], "auteur": a["auteur"]["nom"],
                      "note": a["note"], "commentaire": a["commentaire"], "date_avis": a["date_avis"]}
                     for a in avis]}


@bp.put("/films/<int:film_id>/avis")
@connexion_requise
def enregistrer_avis(film_id):
    """Crée ou remplace l'avis de l'utilisateur connecté : « j'ai vu ce film »."""
    trouver_film(film_id, {"_id": 1})
    v = Validateur(corps_json(), ("note", "commentaire"))
    note = v.entier("note", 0, 10)
    commentaire = v.texte("commentaire", 2000, multiligne=True)
    v.verifier()

    moi = g.utilisateur["id"]
    avis = {"utilisateur_id": moi, "note": note, "commentaire": commentaire,
            "date_avis": maintenant()}
    # Une seule écriture atomique : retire l'ancien avis de l'utilisateur, s'il
    # existe, et ajoute le nouveau. $literal : le texte du commentaire n'est
    # jamais interprété (un « $champ » reste un simple texte).
    avant = get_db().films.find_one_and_update(
        {"_id": film_id},
        [{"$set": {"avis": {"$concatArrays": [
            {"$filter": {"input": "$avis", "cond": {"$ne": ["$$this.utilisateur_id", moi]}}},
            [{"$literal": avis}],
        ]}}}],
        projection={"avis.utilisateur_id": 1}, return_document=ReturnDocument.BEFORE)
    if avant is None:
        raise ErreurAPI(404, f"Film {film_id} introuvable.")
    existait = any(a["utilisateur_id"] == moi for a in avant["avis"])
    del avis["utilisateur_id"]
    return {"avis": avis}, 200 if existait else 201


@bp.delete("/films/<int:film_id>/avis")
@connexion_requise
def supprimer_mon_avis(film_id):
    """Retire son propre avis : le film redevient « à voir »."""
    moi = g.utilisateur["id"]
    resultat = get_db().films.update_one(
        {"_id": film_id, "avis.utilisateur_id": moi}, {"$pull": {"avis": {"utilisateur_id": moi}}})
    if resultat.modified_count == 0:
        raise ErreurAPI(404, "Vous n'avez pas d'avis sur ce film.")
    return "", 204


@bp.delete("/films/<int:film_id>/avis/<int:utilisateur_id>")
@admin_requis
def moderer_avis(film_id, utilisateur_id):
    """Modération : un administrateur supprime l'avis d'un utilisateur."""
    db = get_db()
    film = db.films.find_one_and_update(
        {"_id": film_id, "avis.utilisateur_id": utilisateur_id},
        {"$pull": {"avis": {"utilisateur_id": utilisateur_id}}}, projection={"titre": 1})
    if film is None:
        raise ErreurAPI(404, "Avis introuvable.")
    auteur = db.utilisateurs.find_one({"_id": utilisateur_id}, {"nom": 1})
    nom = auteur["nom"] if auteur else f"l'utilisateur n° {utilisateur_id}"
    journaliser("avis_supprime", cible=f"avis de {nom} sur « {film['titre']} »")
    return "", 204
