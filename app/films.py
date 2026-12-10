"""Ressource « films » : consultation, recherche, ajout, modification, suppression.

Un film est un document de la collection « films » qui contient aussi ses
avis et l'historique de ses prêts (schema/films.json dans le dépôt de la base).
La disponibilité, la note moyenne et l'avis de l'utilisateur sont calculés par
MongoDB à chaque lecture (pipeline d'agrégation).
"""
import re
import unicodedata

from flask import Blueprint, g, request
from pymongo.errors import DuplicateKeyError

from .audit import journaliser
from .auth import connexion_requise
from .db import FRANCAIS, get_db, maintenant, prochain_id
from .erreurs import ErreurAPI, corps_json
from .validation import Validateur, bloc_pagination, pagination, parametre_booleen, parametre_entier

bp = Blueprint("films", __name__)

SUPPORTS = ("physique", "numerique")
# Seuls champs qu'un client peut fournir. Les trois champs « _url » sont des
# liens externes : la base ne stocke que l'adresse.
CHAMPS = ("titre", "titre_original", "annee", "realisateur", "duree_min", "synopsis",
          "support", "format", "emplacement", "affiche_url", "bande_annonce_url",
          "wikipedia_url", "genres")
CHAMPS_FILM = CHAMPS[:-1]
MAX_GENRES = 10
# Tris autorisés : la valeur reçue sert de clé, jamais de nom de champ.
TRIS = {"titre": "titre", "annee": "annee", "note": "_note_x10", "duree_min": "duree_min",
        "date_ajout": "date_ajout"}


def normaliser(texte):
    """Minuscules, sans accents (é → e, œ → oe) : la recherche ignore casse et accents.

    Même règle que normaliser() dans scripts/demo.js du dépôt de la base.
    """
    texte = unicodedata.normalize("NFKD", texte.lower())
    texte = "".join(c for c in texte if not unicodedata.category(c).startswith("M"))
    return texte.replace("œ", "oe").replace("æ", "ae").replace("ß", "ss")


def cle_tri(texte):
    """Ordre alphabétique français : accents et casse ne départagent qu'à égalité."""
    return normaliser(texte), texte


def cles_recherche(film):
    """Textes où cherche ?q= : titre, titre original et réalisateur, normalisés."""
    return [normaliser(film[champ]) for champ in ("titre", "titre_original", "realisateur")
            if film.get(champ)]


def moyenne_arrondie(somme, nombre):
    """Moyenne au dixième, la moitié arrondie vers le haut (7,45 → 7,5), calculée en entiers."""
    if not nombre:
        return None
    return (20 * somme + nombre) // (2 * nombre) / 10


def _moi():
    return g.utilisateur["id"] if g.utilisateur else None


def _calculs():
    """Étapes d'agrégation qui ajoutent à chaque film ses champs calculés."""
    notes = {"$filter": {"input": "$avis.note", "cond": {"$ne": ["$$this", None]}}}
    return [
        {"$addFields": {
            # Prêté si l'un de ses prêts n'a pas de date de retour.
            "disponible": {"$not": [{"$in": [None, "$prets.date_retour"]}]},
            "nb_notes": {"$size": notes},
            "_somme_notes": {"$sum": notes},
            "mon_avis": {"$first": {"$filter": {
                "input": "$avis", "cond": {"$eq": ["$$this.utilisateur_id", _moi()]}}}},
        }},
        # Note moyenne × 10, arrondie comme moyenne_arrondie() : sert au tri par note.
        {"$addFields": {"_note_x10": {"$cond": [
            {"$gt": ["$nb_notes", 0]},
            {"$floor": {"$divide": [{"$add": [{"$multiply": ["$_somme_notes", 20]}, "$nb_notes"]},
                                    {"$multiply": ["$nb_notes", 2]}]}},
            None]}}},
    ]


def _lire_films(filtre, tri=None, decalage=0, limite=0):
    """Films qui vérifient le filtre, avec leurs champs calculés, prêts à renvoyer."""
    etapes = [{"$match": filtre}, *_calculs()]
    if tri:
        champ, sens = tri
        # Les films sans valeur (année inconnue, aucune note...) viennent toujours
        # en dernier ; à égalité, l'ordre d'ajout départage.
        etapes += [{"$addFields": {"_vide": {"$eq": [f"${champ}", None]}}},
                   {"$sort": {"_vide": 1, champ: sens, "_id": 1}}]
    if decalage:
        etapes.append({"$skip": decalage})
    if limite:
        etapes.append({"$limit": limite})
    etapes += [
        {"$lookup": {"from": "utilisateurs", "localField": "ajoute_par", "foreignField": "_id",
                     "pipeline": [{"$project": {"nom": 1}}], "as": "_auteur"}},
        {"$project": {"avis": 0, "prets": 0, "recherche": 0}},
    ]
    return [_film_json(film) for film in get_db().films.aggregate(etapes, collation=FRANCAIS)]


def _film_json(document):
    """Film tel que l'API le renvoie : mêmes champs, dans le même ordre, pour tous les clients."""
    mon_avis = document.get("mon_avis")
    film = {
        "id": document["_id"],
        **{champ: document[champ] for champ in CHAMPS_FILM},
        "ajoute_par": document["ajoute_par"],
        "ajoute_par_nom": document["_auteur"][0]["nom"] if document["_auteur"] else None,
        "date_ajout": document["date_ajout"],
        "genres": sorted(document["genres"], key=cle_tri),
        "disponible": document["disponible"],
        "note_moyenne": None if document["_note_x10"] is None else document["_note_x10"] / 10,
        "nb_notes": document["nb_notes"],
        "mon_avis": mon_avis and {cle: mon_avis[cle] for cle in ("note", "commentaire", "date_avis")},
    }
    film["modifiable"] = peut_modifier(film)
    if g.utilisateur is None:
        # L'emplacement (étagère, chemin du fichier) est une information
        # interne : elle n'est montrée qu'aux utilisateurs connectés.
        film["emplacement"] = None
    return film


def peut_modifier(film):
    """Un film est modifiable par celui qui l'a ajouté et par les administrateurs."""
    utilisateur = g.utilisateur
    return utilisateur is not None and (
        utilisateur["role"] == "admin" or film["ajoute_par"] == utilisateur["id"])


def lire_film(film_id):
    films = _lire_films({"_id": film_id})
    if not films:
        raise ErreurAPI(404, f"Film {film_id} introuvable.")
    return films[0]


def trouver_film(film_id, projection):
    """Document brut du film (champs choisis), ou 404."""
    film = get_db().films.find_one({"_id": film_id}, projection)
    if film is None:
        raise ErreurAPI(404, f"Film {film_id} introuvable.")
    return film


def _film_modifiable(film_id):
    film = lire_film(film_id)
    if not film["modifiable"]:
        raise ErreurAPI(403, "Seuls la personne qui a ajouté ce film et les "
                             "administrateurs peuvent le modifier ou le supprimer.")
    return film


def valider_film(donnees, partiel=False):
    """Contrôle et nettoie les champs d'un film.

    Renvoie (valeurs des champs, liste des genres ou None si absente).
    Avec ``partiel`` (PATCH), seuls les champs fournis sont pris en compte ;
    sinon (POST, PUT, import) les champs absents sont remis à vide.
    """
    v = Validateur(donnees, CHAMPS)
    lecteurs = {
        "titre": lambda: v.texte("titre", 255, obligatoire=True),
        "titre_original": lambda: v.texte("titre_original", 255),
        "annee": lambda: v.entier("annee", 1888, 2100),
        "realisateur": lambda: v.texte("realisateur", 255),
        "duree_min": lambda: v.entier("duree_min", 1, 32767),
        "synopsis": lambda: v.texte("synopsis", 5000, multiligne=True),
        "support": lambda: v.choix("support", SUPPORTS, obligatoire=True),
        "format": lambda: v.texte("format", 30),
        "emplacement": lambda: v.texte("emplacement", 255),
        "affiche_url": lambda: v.url_https("affiche_url", 500),
        "bande_annonce_url": lambda: v.url_https("bande_annonce_url", 500),
        "wikipedia_url": lambda: v.url_https("wikipedia_url", 500, domaine="wikipedia.org"),
    }
    valeurs = {champ: lire() for champ, lire in lecteurs.items()
               if champ in v or not partiel}
    genres = None
    if "genres" in v or not partiel:
        genres = v.liste_textes("genres", 50, MAX_GENRES)
    v.verifier()
    return valeurs, genres


def noms_de_genres(noms, connus=None):
    """Nom de chaque genre tel qu'il est écrit dans la base ; les genres inconnus sont créés.

    « science-fiction » devient « Science-fiction » si ce genre existe déjà :
    l'index unique de la collection genres ignore la casse. ``connus`` évite
    de chercher plusieurs fois le même genre pendant un import.
    """
    connus = {} if connus is None else connus
    genres = get_db().genres
    resultat = []
    for nom in noms:
        if nom.lower() not in connus:
            genre = genres.find_one({"nom": nom}, collation=FRANCAIS)
            if genre is None:
                try:
                    genres.insert_one({"_id": prochain_id("genres"), "nom": nom})
                    genre = {"nom": nom}
                except DuplicateKeyError:       # créé au même instant par une autre requête
                    genre = genres.find_one({"nom": nom}, collation=FRANCAIS)
            connus[nom.lower()] = genre["nom"]
        if connus[nom.lower()] not in resultat:
            resultat.append(connus[nom.lower()])
    return sorted(resultat, key=cle_tri)


def nouveau_film(film_id, valeurs, genres):
    """Document d'un nouveau film, ajouté par l'utilisateur courant, sans avis ni prêt."""
    film = {"_id": film_id, **{champ: valeurs.get(champ) for champ in CHAMPS_FILM},
            "genres": genres, "ajoute_par": g.utilisateur["id"], "date_ajout": maintenant(),
            "avis": [], "prets": []}
    film["recherche"] = cles_recherche(film)
    return film


def _libelle(film_id, titre):
    return f"film n° {film_id} « {titre} »"


@bp.get("/films")
def lister_films():
    """Liste paginée, avec recherche et filtres passés dans l'URL."""
    filtre = {}
    q = "".join(c for c in " ".join(request.args.get("q", "").split())[:100]
                if unicodedata.category(c) != "Cc")
    if q:
        # Recherche insensible à la casse et aux accents. Le texte saisi est
        # cherché tel quel : re.escape neutralise les caractères spéciaux.
        filtre["recherche"] = {"$regex": re.escape(normaliser(q))}
    if genre := request.args.get("genre", "").strip():
        filtre["genres"] = genre[:50]           # casse ignorée (collation)
    if support := request.args.get("support", "").strip():
        if support not in SUPPORTS:
            raise ErreurAPI(400, "Le paramètre « support » doit valoir « physique » ou « numerique ».")
        filtre["support"] = support
    if (annee := parametre_entier("annee", None, 1888, 2100)) is not None:
        filtre["annee"] = annee
    if (disponible := parametre_booleen("disponible")) is not None:
        pret_en_cours = {"$elemMatch": {"date_retour": None}}
        filtre["prets"] = {"$not": pret_en_cours} if disponible else pret_en_cours
    # Les deux filtres suivants dépendent de l'utilisateur : ils exigent un jeton.
    vu, mes_ajouts = parametre_booleen("vu"), parametre_booleen("mes_ajouts")
    if (vu is not None or mes_ajouts) and g.utilisateur is None:
        raise ErreurAPI(401, "Les filtres « vu » et « mes_ajouts » demandent d'être connecté.")
    if vu is not None:
        filtre["avis.utilisateur_id"] = _moi() if vu else {"$ne": _moi()}
    if mes_ajouts:
        filtre["ajoute_par"] = _moi()

    tri = request.args.get("tri") or "titre"
    ordre = (request.args.get("ordre") or "asc").lower()
    if tri not in TRIS or ordre not in ("asc", "desc"):
        raise ErreurAPI(400, f"Tri invalide : tri parmi {sorted(TRIS)}, ordre « asc » ou « desc ».")
    page, par_page, decalage = pagination()

    total = get_db().films.count_documents(filtre, collation=FRANCAIS)
    films = _lire_films(filtre, (TRIS[tri], 1 if ordre == "asc" else -1), decalage, par_page)
    return {"films": films, "pagination": bloc_pagination(page, par_page, total)}


@bp.post("/films")
@connexion_requise
def creer_film():
    valeurs, genres = valider_film(corps_json())
    film = nouveau_film(prochain_id("films"), valeurs, noms_de_genres(genres))
    get_db().films.insert_one(film)
    journaliser("film_cree", cible=_libelle(film["_id"], film["titre"]))
    return ({"film": lire_film(film["_id"])}, 201,
            {"Location": f"{request.path.rstrip('/')}/{film['_id']}"})


@bp.get("/films/<int:film_id>")
def detail_film(film_id):
    return {"film": lire_film(film_id)}


@bp.route("/films/<int:film_id>", methods=["PUT", "PATCH"])
@connexion_requise
def modifier_film(film_id):
    """PUT remplace le film entier, PATCH ne modifie que les champs fournis."""
    film = _film_modifiable(film_id)
    valeurs, genres = valider_film(corps_json(), partiel=request.method == "PATCH")
    modifications = dict(valeurs)
    if genres is not None:
        modifications["genres"] = noms_de_genres(genres)
    if modifications:
        modifications["recherche"] = cles_recherche({**film, **modifications})
        get_db().films.update_one({"_id": film_id}, {"$set": modifications})
    journaliser("film_modifie", cible=_libelle(film_id, valeurs.get("titre", film["titre"])))
    return {"film": lire_film(film_id)}


@bp.delete("/films/<int:film_id>")
@connexion_requise
def supprimer_film(film_id):
    """Supprime le film, et avec lui ses avis et ses prêts : une seule écriture."""
    film = _film_modifiable(film_id)
    get_db().films.delete_one({"_id": film_id})
    journaliser("film_supprime", cible=_libelle(film_id, film["titre"]))
    return "", 204
