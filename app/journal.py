"""Consultation du journal d'audit (réservée aux administrateurs)."""
from flask import Blueprint, request

from .auth import admin_requis
from .db import get_db
from .validation import bloc_pagination, pagination

bp = Blueprint("journal", __name__)

CHAMPS = ("date_action", "utilisateur_id", "utilisateur_nom", "action", "cible", "details")


@bp.get("/journal")
@admin_requis
def lire_journal():
    """Entrées de la plus récente à la plus ancienne ; ?action= filtre par type."""
    action = request.args.get("action", "").strip()
    filtre = {"action": action[:40]} if action else {}
    page, par_page, decalage = pagination(50)
    journal = get_db().journal
    total = journal.count_documents(filtre)
    entrees = [{"id": e["_id"], **{champ: e[champ] for champ in CHAMPS}}
               for e in journal.find(filtre, sort=[("_id", -1)], skip=decalage, limit=par_page)]
    return {"journal": entrees, "actions": sorted(journal.distinct("action")),
            "pagination": bloc_pagination(page, par_page, total)}
