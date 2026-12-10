"""Export et import du catalogue sous forme d'un fichier JSON.

Le fichier ne contient que le catalogue (films et genres) : ni comptes,
ni avis, ni prêts, donc aucune donnée personnelle.
"""
from datetime import datetime, timezone

from flask import Blueprint

from .audit import journaliser
from .auth import admin_requis, connexion_requise
from .db import FRANCAIS, get_db, prochain_id
from .erreurs import ErreurAPI, corps_json
from .films import CHAMPS_FILM, cle_tri, noms_de_genres, nouveau_film, valider_film

bp = Blueprint("echanges", __name__)

FORMAT = "videotheque-rt0705"
MAX_FILMS_IMPORT = 500


def _pluriel(nombre, mot):
    """1 film, 2 films."""
    return f"{nombre} {mot}{'s' if nombre > 1 else ''}"


@bp.get("/export")
@connexion_requise
def exporter():
    documents = get_db().films.find({}, {**dict.fromkeys(CHAMPS_FILM, 1), "genres": 1},
                                    sort=[("titre", 1), ("_id", 1)], collation=FRANCAIS)
    films = [{**{champ: film[champ] for champ in CHAMPS_FILM},
              "genres": sorted(film["genres"], key=cle_tri)} for film in documents]
    journaliser("export", details=_pluriel(len(films), "film"))
    return {"format": FORMAT, "version": 1,
            "exporte_le": datetime.now(timezone.utc).replace(microsecond=0),
            "films": films}


@bp.post("/import")
@admin_requis
def importer():
    """Ajoute les films d'un fichier d'export.

    Tout ou rien : si un seul film est invalide, rien n'est ajouté et la
    réponse liste toutes les erreurs. Un film déjà présent (même titre, même
    année, même support) est ignoré. Les films acceptés sont ajoutés en une
    seule écriture (insert_many).
    """
    films = corps_json().get("films")
    if not isinstance(films, list) or not films:
        raise ErreurAPI(400, "Données invalides.",
                        {"films": "Doit être une liste non vide de films."})
    if len(films) > MAX_FILMS_IMPORT:
        raise ErreurAPI(400, "Données invalides.",
                        {"films": f"{MAX_FILMS_IMPORT} films au plus par import."})

    valides, erreurs = [], {}
    for indice, brut in enumerate(films):
        if not isinstance(brut, dict):
            erreurs[f"films[{indice}]"] = "Doit être un objet JSON."
            continue
        try:
            valides.append(valider_film(brut))
        except ErreurAPI as e:
            for champ, message in e.details.items():
                erreurs[f"films[{indice}].{champ}"] = message
    if erreurs:
        raise ErreurAPI(400, "Import refusé : aucun film n'a été ajouté.", erreurs)

    def cle(titre, annee, support):
        return titre.lower(), annee, support

    films = get_db().films
    connus = {cle(f["titre"], f["annee"], f["support"])
              for f in films.find({}, {"titre": 1, "annee": 1, "support": 1})}
    nouveaux, ignores = [], []
    for valeurs, genres in valides:
        identite = cle(valeurs["titre"], valeurs["annee"], valeurs["support"])
        if identite in connus:
            ignores.append(valeurs["titre"])
            continue
        connus.add(identite)
        nouveaux.append((valeurs, genres))
    if nouveaux:
        premier, genres_connus = prochain_id("films", len(nouveaux)), {}
        films.insert_many([nouveau_film(premier + rang, valeurs, noms_de_genres(genres, genres_connus))
                           for rang, (valeurs, genres) in enumerate(nouveaux)])
    importes = len(nouveaux)
    journaliser("import", details=f"{_pluriel(importes, 'film')} ajouté{'s' if importes > 1 else ''}, "
                                  f"{len(ignores)} déjà présent{'s' if len(ignores) > 1 else ''}")
    return {"importes": importes, "ignores": ignores}
