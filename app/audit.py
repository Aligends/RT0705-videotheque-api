"""Écriture dans le journal d'audit."""
from flask import g

from .db import get_db, maintenant, prochain_id

_UTILISATEUR_COURANT = object()


def journaliser(action, cible=None, details=None, utilisateur=_UTILISATEUR_COURANT):
    """Ajoute une entrée au journal, juste après l'opération qu'elle décrit.

    Elle n'est écrite que si l'opération a réussi : une opération refusée ne
    laisse aucune trace d'opération réussie. Par défaut l'auteur est
    l'utilisateur de la requête. Le compte de l'API peut ajouter des entrées,
    jamais les modifier ni les supprimer.
    """
    if utilisateur is _UTILISATEUR_COURANT:
        utilisateur = g.get("utilisateur")
    get_db().journal.insert_one({
        "_id": prochain_id("journal"),
        "date_action": maintenant(),
        "utilisateur_id": utilisateur["id"] if utilisateur else None,
        "utilisateur_nom": utilisateur["nom"] if utilisateur else None,
        "action": action,
        "cible": cible[:300] if cible else None,
        "details": details,
    })
