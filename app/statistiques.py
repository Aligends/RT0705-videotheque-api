"""Chiffres clés de la vidéothèque."""
from flask import Blueprint, g

from .db import FRANCAIS, get_db
from .films import moyenne_arrondie

bp = Blueprint("statistiques", __name__)

NOTES = {"$filter": {"input": "$avis.note", "cond": {"$ne": ["$$this", None]}}}


@bp.get("/statistiques")
def statistiques():
    """Chiffres publics, complétés par ceux de l'utilisateur s'il est connecté.

    Une seule agrégation : $facet calcule chaque série de chiffres sur
    l'ensemble des films, avis et prêts compris.
    """
    db = get_db()
    resultat = next(db.films.aggregate([{"$facet": {
        "totaux": [{"$group": {
            "_id": None,
            "nb_films": {"$sum": 1},
            "nb_physiques": {"$sum": {"$cond": [{"$eq": ["$support", "physique"]}, 1, 0]}},
            "nb_numeriques": {"$sum": {"$cond": [{"$eq": ["$support", "numerique"]}, 1, 0]}},
            "duree_totale_min": {"$sum": "$duree_min"},
            "somme_notes": {"$sum": {"$sum": NOTES}},
            "nb_notes": {"$sum": {"$size": NOTES}},
            "nb_prets_en_cours": {"$sum": {"$size": {"$filter": {
                "input": "$prets", "cond": {"$eq": ["$$this.date_retour", None]}}}}},
        }}],
        "par_genre": [
            {"$unwind": "$genres"},
            {"$group": {"_id": "$genres", "nb_films": {"$sum": 1}}},
            {"$sort": {"nb_films": -1, "_id": 1}},
        ],
        "par_decennie": [
            {"$match": {"annee": {"$ne": None}}},
            {"$group": {"_id": {"$subtract": ["$annee", {"$mod": ["$annee", 10]}]},
                        "nb_films": {"$sum": 1}}},
            {"$sort": {"_id": 1}},
        ],
        "mieux_notes": [
            {"$project": {"titre": 1, "annee": 1, "affiche_url": 1,
                          "somme": {"$sum": NOTES}, "nb": {"$size": NOTES}}},
            {"$match": {"nb": {"$gt": 0}}},
            # Classement sur la moyenne exacte ; l'arrondi n'est fait qu'à l'affichage.
            {"$addFields": {"_moyenne": {"$divide": ["$somme", "$nb"]}}},
            {"$sort": {"_moyenne": -1, "nb": -1, "titre": 1, "_id": 1}},
            {"$limit": 5},
        ],
    }}], collation=FRANCAIS))
    totaux = resultat["totaux"][0] if resultat["totaux"] else {}

    stats = {
        "nb_films": totaux.get("nb_films", 0),
        "nb_physiques": totaux.get("nb_physiques", 0),
        "nb_numeriques": totaux.get("nb_numeriques", 0),
        "duree_totale_min": totaux.get("duree_totale_min", 0),
        "note_moyenne": moyenne_arrondie(totaux.get("somme_notes", 0), totaux.get("nb_notes", 0)),
        "nb_notes": totaux.get("nb_notes", 0),
        "nb_prets_en_cours": totaux.get("nb_prets_en_cours", 0),
        "films_par_genre": [{"genre": d["_id"], "nb_films": d["nb_films"]}
                            for d in resultat["par_genre"]],
        "films_par_decennie": [{"decennie": d["_id"], "nb_films": d["nb_films"]}
                               for d in resultat["par_decennie"]],
        "mieux_notes": [{"id": d["_id"], "titre": d["titre"], "annee": d["annee"],
                         "affiche_url": d["affiche_url"],
                         "note_moyenne": moyenne_arrondie(d["somme"], d["nb"]), "nb_notes": d["nb"]}
                        for d in resultat["mieux_notes"]],
    }

    if g.utilisateur:
        moi = next(db.films.aggregate([
            {"$match": {"avis.utilisateur_id": g.utilisateur["id"]}},
            {"$group": {"_id": None, "nb_vus": {"$sum": 1}, "duree_vue_min": {"$sum": "$duree_min"}}},
        ]), {"nb_vus": 0, "duree_vue_min": 0})
        stats["mes_statistiques"] = {"nb_vus": moi["nb_vus"], "duree_vue_min": moi["duree_vue_min"],
                                     "nb_a_voir": stats["nb_films"] - moi["nb_vus"]}
    return {"statistiques": stats}
