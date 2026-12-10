"""Administration des comptes (réservée aux administrateurs)."""
from flask import Blueprint, g
from pymongo import ReturnDocument

from .audit import journaliser
from .auth import PROJECTION_UTILISATEUR, admin_requis, utilisateur_json
from .db import FRANCAIS, get_db
from .erreurs import ErreurAPI, corps_json
from .validation import Validateur, bloc_pagination, pagination, parametre_booleen

bp = Blueprint("utilisateurs", __name__)

ROLES = ("admin", "membre")


def _autre_compte(utilisateur_id):
    """Un administrateur ne peut pas changer ses propres droits ni se supprimer :
    il reste ainsi toujours au moins un administrateur actif."""
    if utilisateur_id == g.utilisateur["id"]:
        raise ErreurAPI(409, "Vous ne pouvez pas modifier ni supprimer votre propre compte ici.")


@bp.get("/utilisateurs")
@admin_requis
def lister_utilisateurs():
    """Liste paginée ; ?actif=false ne garde que les comptes en attente ou désactivés."""
    actif = parametre_booleen("actif")
    filtre = {} if actif is None else {"actif": actif}
    page, par_page, decalage = pagination(50)
    utilisateurs = get_db().utilisateurs
    total = utilisateurs.count_documents(filtre)
    comptes = utilisateurs.find(filtre, PROJECTION_UTILISATEUR, collation=FRANCAIS,
                                sort=[("actif", 1), ("nom", 1), ("_id", 1)],
                                skip=decalage, limit=par_page)
    return {"utilisateurs": [utilisateur_json(compte) for compte in comptes],
            "pagination": bloc_pagination(page, par_page, total)}


@bp.patch("/utilisateurs/<int:utilisateur_id>")
@admin_requis
def modifier_utilisateur(utilisateur_id):
    """Change le rôle d'un compte ou l'active / le désactive.

    Tous les jetons du compte sont révoqués : le nouveau niveau de droits
    s'applique immédiatement.
    """
    _autre_compte(utilisateur_id)
    v = Validateur(corps_json(), ("role", "actif"))
    role, actif = v.choix("role", ROLES), v.booleen("actif")
    if role is None and actif is None and not v.erreurs:
        v.erreur("role", "Indiquez « role » ou « actif ».")
    v.verifier()

    modifications = {cle: valeur for cle, valeur in (("role", role), ("actif", actif))
                     if valeur is not None}
    avant = get_db().utilisateurs.find_one_and_update(
        {"_id": utilisateur_id}, {"$set": modifications, "$inc": {"version_jeton": 1}},
        projection=PROJECTION_UTILISATEUR, return_document=ReturnDocument.BEFORE)
    if avant is None:
        raise ErreurAPI(404, f"Utilisateur {utilisateur_id} introuvable.")
    apres = {**avant, **modifications}
    changements = []
    if apres["role"] != avant["role"]:
        changements.append(f"rôle : {avant['role']} → {apres['role']}")
    if apres["actif"] != avant["actif"]:
        changements.append("compte activé" if apres["actif"] else "compte désactivé")
    journaliser("utilisateur_modifie", cible=avant["email"],
                details=", ".join(changements) or "aucun changement")
    return {"utilisateur": utilisateur_json(apres)}


@bp.delete("/utilisateurs/<int:utilisateur_id>")
@admin_requis
def supprimer_utilisateur(utilisateur_id):
    """Supprime le compte et ses avis ; les films qu'il a ajoutés sont conservés.

    Le compte est supprimé en premier : ses jetons cessent aussitôt de
    fonctionner. Le journal garde son nom et son identifiant.
    """
    _autre_compte(utilisateur_id)
    db = get_db()
    compte = db.utilisateurs.find_one_and_delete({"_id": utilisateur_id}, projection={"email": 1})
    if compte is None:
        raise ErreurAPI(404, f"Utilisateur {utilisateur_id} introuvable.")
    db.films.update_many({"avis.utilisateur_id": utilisateur_id},
                         {"$pull": {"avis": {"utilisateur_id": utilisateur_id}}})
    db.films.update_many({"ajoute_par": utilisateur_id}, {"$set": {"ajoute_par": None}})
    journaliser("utilisateur_supprime", cible=compte["email"])
    return "", 204
