"""Ressource « prêts » : prêt d'un film sur support physique, puis retour.

Les prêts sont rangés dans le document de leur film (tableau « prets »). Les
dates de prêt sont des jours entiers, stockés comme dates BSON à minuit UTC.
Les prêts contiennent le nom des emprunteurs : toutes ces routes sont
réservées aux utilisateurs connectés.
"""
from datetime import date, datetime, timezone

from flask import Blueprint, request

from .audit import journaliser
from .auth import admin_requis, connexion_requise
from .db import get_db, prochain_id
from .erreurs import ErreurAPI, corps_json
from .films import trouver_film
from .validation import Validateur, bloc_pagination, pagination, parametre_booleen

bp = Blueprint("prets", __name__)


def _minuit(jour):
    """Jour → date BSON (minuit UTC)."""
    return datetime(jour.year, jour.month, jour.day, tzinfo=timezone.utc) if jour else None


def _jour(instant):
    """Date BSON → jour (AAAA-MM-JJ en JSON)."""
    return instant.date() if instant else None


def _pret_json(film, pret):
    retour_prevu = _jour(pret["date_retour_prevue"])
    en_cours = pret["date_retour"] is None
    return {
        "id": pret["_id"], "film_id": film["_id"], "film_titre": film["titre"],
        "emprunteur": pret["emprunteur"], "date_pret": _jour(pret["date_pret"]),
        "date_retour_prevue": retour_prevu, "date_retour": _jour(pret["date_retour"]),
        "commentaire": pret["commentaire"], "en_cours": en_cours,
        "en_retard": en_cours and retour_prevu is not None and retour_prevu < date.today(),
    }


def _lire_pret(pret_id):
    """Renvoie (film, prêt) ; le film n'a que son identifiant et son titre."""
    film = get_db().films.find_one({"prets._id": pret_id}, {"titre": 1, "prets.$": 1})
    if film is None:
        raise ErreurAPI(404, f"Prêt {pret_id} introuvable.")
    return film, film["prets"][0]


@bp.get("/prets")
@connexion_requise
def lister_prets():
    """Liste paginée ; ?en_cours=true ne garde que les films non rendus."""
    en_cours = parametre_booleen("en_cours")
    page, par_page, decalage = pagination(50)
    etapes = [{"$unwind": "$prets"}]
    if en_cours is not None:
        etapes.append({"$match": {"prets.date_retour": None if en_cours else {"$ne": None}}})
    etapes.append({"$facet": {
        "total": [{"$count": "n"}],
        "page": [{"$sort": {"prets.date_pret": -1, "prets._id": -1}},
                 {"$skip": decalage}, {"$limit": par_page},
                 {"$project": {"titre": 1, "prets": 1}}],
    }})
    resultat = next(get_db().films.aggregate(etapes))
    total = resultat["total"][0]["n"] if resultat["total"] else 0
    return {"prets": [_pret_json(film, film["prets"]) for film in resultat["page"]],
            "pagination": bloc_pagination(page, par_page, total)}


@bp.get("/films/<int:film_id>/prets")
@connexion_requise
def prets_du_film(film_id):
    """Historique des prêts d'un film."""
    film = trouver_film(film_id, {"titre": 1, "prets": 1})
    prets = sorted(film["prets"], key=lambda p: (p["date_pret"], p["_id"]), reverse=True)
    return {"prets": [_pret_json(film, pret) for pret in prets]}


@bp.post("/films/<int:film_id>/prets")
@connexion_requise
def preter_film(film_id):
    film = trouver_film(film_id, {"titre": 1, "support": 1})
    v = Validateur(corps_json(), ("emprunteur", "date_pret", "date_retour_prevue", "commentaire"))
    emprunteur = v.texte("emprunteur", 100, obligatoire=True)
    commentaire = v.texte("commentaire", 500, multiligne=True)
    date_pret = v.date("date_pret") or date.today()
    retour_prevu = v.date("date_retour_prevue")
    if date_pret > date.today():
        v.erreur("date_pret", "Ne peut pas être dans le futur.")
    if retour_prevu and retour_prevu < date_pret:
        v.erreur("date_retour_prevue", "Ne peut pas précéder la date du prêt.")
    v.verifier()

    if film["support"] != "physique":
        raise ErreurAPI(409, "Seuls les films sur support physique peuvent être prêtés.")
    pret = {"_id": prochain_id("prets"), "emprunteur": emprunteur, "date_pret": _minuit(date_pret),
            "date_retour_prevue": _minuit(retour_prevu), "date_retour": None,
            "commentaire": commentaire}
    # Le prêt n'est ajouté que si aucun autre n'est en cours : la vérification
    # et l'ajout forment une seule écriture, atomique.
    resultat = get_db().films.update_one(
        {"_id": film_id, "prets": {"$not": {"$elemMatch": {"date_retour": None}}}},
        {"$push": {"prets": pret}})
    if resultat.matched_count == 0:
        trouver_film(film_id, {"_id": 1})       # 404 s'il vient d'être supprimé
        raise ErreurAPI(409, "Ce film est déjà prêté.")
    journaliser("pret_cree", cible=f"« {film['titre']} » prêté à {emprunteur}")
    return {"pret": _pret_json(film, pret)}, 201


@bp.post("/prets/<int:pret_id>/retour")
@connexion_requise
def retour_pret(pret_id):
    """Enregistre le retour du film (aujourd'hui, ou à la date fournie)."""
    film, pret = _lire_pret(pret_id)
    if pret["date_retour"] is not None:
        raise ErreurAPI(409, "Ce film a déjà été rendu.")
    donnees = request.get_json(silent=True)     # corps facultatif
    v = Validateur(donnees if isinstance(donnees, dict) else {}, ("date_retour",))
    date_retour = v.date("date_retour") or date.today()
    if date_retour < _jour(pret["date_pret"]):
        v.erreur("date_retour", "Ne peut pas précéder la date du prêt.")
    elif date_retour > date.today():
        v.erreur("date_retour", "Ne peut pas être dans le futur.")
    v.verifier()

    # Écriture conditionnelle : deux retours simultanés ne s'enregistrent pas deux fois.
    resultat = get_db().films.update_one(
        {"_id": film["_id"], "prets": {"$elemMatch": {"_id": pret_id, "date_retour": None}}},
        {"$set": {"prets.$.date_retour": _minuit(date_retour)}})
    if resultat.matched_count == 0:
        raise ErreurAPI(409, "Ce film a déjà été rendu.")
    journaliser("pret_retour", cible=f"« {film['titre']} » rendu par {pret['emprunteur']}")
    return {"pret": _pret_json(*_lire_pret(pret_id))}


@bp.delete("/prets/<int:pret_id>")
@admin_requis
def supprimer_pret(pret_id):
    """Retire un prêt de l'historique (administrateur)."""
    film, pret = _lire_pret(pret_id)
    get_db().films.update_one({"_id": film["_id"]}, {"$pull": {"prets": {"_id": pret_id}}})
    journaliser("pret_supprime", cible=f"prêt de « {film['titre']} » à {pret['emprunteur']}")
    return "", 204
