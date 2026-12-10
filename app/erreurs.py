"""Erreurs de l'API : toutes les réponses d'erreur sont au format JSON."""
import json

from flask import jsonify, request
from pymongo.errors import BulkWriteError, ConnectionFailure, OperationFailure, PyMongoError
from werkzeug.exceptions import HTTPException

MESSAGES_HTTP = {
    400: "Requête invalide.",
    404: "Ressource introuvable.",
    405: "Méthode non autorisée.",
    413: "Requête trop volumineuse.",
    415: "Type de contenu non pris en charge : envoyez du JSON.",
}
DOCUMENT_REFUSE = 121           # code MongoDB : document refusé par le validateur
AUTHENTIFICATION_REFUSEE = 18   # code MongoDB : compte ou mot de passe refusé


class ErreurAPI(Exception):
    def __init__(self, code, message, details=None, entetes=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.entetes = entetes


def reponse_erreur(code, message, details=None, entetes=None):
    erreur = {"code": code, "message": message}
    if details:
        erreur["details"] = details
    reponse = jsonify({"erreur": erreur})
    reponse.status_code = code
    reponse.headers.update(entetes or {})
    return reponse


def corps_json():
    """Renvoie le corps JSON de la requête, qui doit être un objet."""
    try:
        donnees = request.get_json(silent=True)
        # JSON accepte des moitiés de caractère isolées (\ud800) que BSON refuse.
        json.dumps(donnees, ensure_ascii=False).encode("utf-8")
    except (RecursionError, UnicodeError):   # imbriqué sur des milliers de niveaux, ou mal encodé
        donnees = None
    if not isinstance(donnees, dict):
        raise ErreurAPI(400, "Le corps de la requête doit être un objet JSON "
                             "(en-tête Content-Type: application/json).")
    return donnees


def _codes(erreur):
    if isinstance(erreur, BulkWriteError):
        return {e.get("code") for e in erreur.details.get("writeErrors", [])}
    return {getattr(erreur, "code", None)}


def init_app(app):
    @app.errorhandler(ErreurAPI)
    def erreur_api(e):
        return reponse_erreur(e.code, e.message, e.details, e.entetes)

    @app.errorhandler(HTTPException)
    def erreur_http(e):
        return reponse_erreur(e.code, MESSAGES_HTTP.get(e.code, e.description))

    @app.errorhandler(PyMongoError)
    def erreur_base(e):
        if DOCUMENT_REFUSE in _codes(e):
            # Filet de sécurité : document que la validation de l'API a laissé
            # passer mais que le validateur de la collection refuse.
            app.logger.warning("Document refusé par le validateur de la base : %s", e)
            return reponse_erreur(400, "Données invalides.")
        if (isinstance(e, ConnectionFailure) or e.timeout
                or (isinstance(e, OperationFailure) and e.code == AUTHENTIFICATION_REFUSEE)):
            # Base injoignable, opération trop longue, ou compte de l'API refusé.
            app.logger.error("Base de données indisponible : %s", e)
            return reponse_erreur(503, "Base de données indisponible.", entetes={"Retry-After": "5"})
        app.logger.exception(e)
        return reponse_erreur(500, "Erreur interne du serveur.")

    @app.errorhandler(Exception)
    def erreur_interne(e):
        # Le détail part dans les journaux du serveur, jamais dans la réponse.
        app.logger.exception(e)
        return reponse_erreur(500, "Erreur interne du serveur.")
