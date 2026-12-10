"""Comptes, authentification par jeton signé et contrôle des rôles."""
import hashlib
import math
import re
import secrets
import string
from datetime import timedelta
from functools import wraps

from flask import Blueprint, current_app, g, request
from itsdangerous import BadData, URLSafeTimedSerializer
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

from .audit import journaliser
from .db import get_db, maintenant, prochain_id
from .erreurs import ErreurAPI, corps_json
from .validation import Validateur

bp = Blueprint("auth", __name__)

# Champs d'un compte renvoyés par l'API : jamais l'empreinte du mot de passe.
CHAMPS_UTILISATEUR = ("nom", "email", "role", "actif", "date_creation", "derniere_connexion")
PROJECTION_UTILISATEUR = dict.fromkeys(CHAMPS_UTILISATEUR, 1)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MOT_DE_PASSE_MIN, MOT_DE_PASSE_MAX = 10, 128
CHIFFRES = frozenset(string.digits)
SYMBOLES = string.punctuation + " "
# Mots de passe trop courants, comparés à la racine du mot de passe (voir
# _racine) : « Motdepasse123! » est refusé comme « motdepasse ».
MOTS_DE_PASSE_COURANTS = frozenset({
    "motdepasse", "password", "passw0rd", "p@ssw0rd", "azerty", "azertyuiop",
    "qwerty", "qwertyuiop", "admin", "administrateur", "bonjour", "soleil",
    "iloveyou", "welcome", "videotheque",
    "123456789", "1234567890", "0123456789", "987654321", "0987654321",
})
# Ces deux routes servent justement à obtenir un jeton : un ancien jeton
# envoyé avec la requête y est ignoré.
ROUTES_SANS_JETON = frozenset({"auth.inscription", "auth.connexion"})
DEMANDE_JETON = {"WWW-Authenticate": 'Bearer realm="videotheque"'}

_empreinte_factice = None


def utilisateur_json(document):
    """Compte tel que l'API le renvoie : l'identifiant « _id » devient « id »."""
    return {"id": document["_id"], **{champ: document[champ] for champ in CHAMPS_UTILISATEUR}}


# --- jetons -------------------------------------------------------------

def _serialiseur():
    return URLSafeTimedSerializer(
        current_app.config["SECRET_KEY"], salt="jeton-api",
        signer_kwargs={"key_derivation": "hmac", "digest_method": hashlib.sha256},
    )


def creer_jeton(utilisateur_id, version):
    """Jeton signé (HMAC-SHA256) et horodaté : identifiant + version du compte."""
    return _serialiseur().dumps({"id": utilisateur_id, "v": version})


def identifier_utilisateur():
    """Avant chaque requête : lit le jeton éventuel et charge l'utilisateur.

    Sans en-tête Authorization, la requête est anonyme (g.utilisateur = None).
    Un jeton présent mais invalide, expiré, révoqué ou lié à un compte
    désactivé est toujours refusé (401), même sur une route publique.
    """
    g.utilisateur = None
    entete = request.headers.get("Authorization")
    if entete is None or request.endpoint in ROUTES_SANS_JETON:
        return
    if not entete.startswith("Bearer "):
        raise ErreurAPI(401, "En-tête Authorization invalide : « Bearer <jeton> » attendu.",
                        entetes=DEMANDE_JETON)
    try:
        contenu = _serialiseur().loads(entete[len("Bearer "):].strip(),
                                       max_age=current_app.config["DUREE_JETON_S"])
    except BadData:   # signature fausse, jeton altéré ou expiré
        contenu = None
    compte = None
    if isinstance(contenu, dict) and isinstance(contenu.get("id"), int):
        compte = get_db().utilisateurs.find_one(
            {"_id": contenu["id"]}, {**PROJECTION_UTILISATEUR, "version_jeton": 1})
    if compte is None or not compte["actif"] or compte["version_jeton"] != contenu.get("v"):
        raise ErreurAPI(401, "Jeton invalide ou expiré.", entetes=DEMANDE_JETON)
    g.utilisateur = utilisateur_json(compte)


def connexion_requise(vue):
    """Réserve la route aux utilisateurs connectés (401 sinon)."""

    @wraps(vue)
    def enveloppe(*args, **kwargs):
        if g.utilisateur is None:
            raise ErreurAPI(401, "Authentification requise (en-tête Authorization: Bearer <jeton>).",
                            entetes=DEMANDE_JETON)
        return vue(*args, **kwargs)

    return enveloppe


def admin_requis(vue):
    """Réserve la route aux administrateurs (401 sans jeton, 403 sinon)."""

    @wraps(vue)
    @connexion_requise
    def enveloppe(*args, **kwargs):
        if g.utilisateur["role"] != "admin":
            raise ErreurAPI(403, "Action réservée aux administrateurs.")
        return vue(*args, **kwargs)

    return enveloppe


# --- mots de passe ------------------------------------------------------

def _racine(mot_de_passe):
    """Le mot de passe en minuscules, sans les chiffres ni les symboles ajoutés
    au début ou à la fin pour satisfaire la règle : « Motdepasse123! » donne
    « motdepasse ». Sans lettre, les chiffres restent : « 1234567890! » donne
    « 1234567890 »."""
    bas = mot_de_passe.lower()
    return bas.strip(string.digits + SYMBOLES) or bas.strip(SYMBOLES)


def controler_mot_de_passe(mot_de_passe, email="", nom=""):
    """Renvoie un message si le mot de passe est refusé, None s'il est accepté.

    Règle : de 10 à 128 caractères, dont au moins un chiffre et un caractère
    spécial (ni lettre ni chiffre : ponctuation, symbole ou espace). Un mot de
    passe courant, ou qui reprend l'adresse e-mail ou le nom, reste refusé,
    même complété de chiffres ou de symboles.
    """
    if not isinstance(mot_de_passe, str) or len(mot_de_passe) < MOT_DE_PASSE_MIN:
        return f"{MOT_DE_PASSE_MIN} caractères au minimum."
    if len(mot_de_passe) > MOT_DE_PASSE_MAX:
        return f"{MOT_DE_PASSE_MAX} caractères au plus."
    if "\x00" in mot_de_passe:
        return "Contient des caractères non autorisés."
    manque = []
    if CHIFFRES.isdisjoint(mot_de_passe):
        manque.append("un chiffre")
    if mot_de_passe.isalnum():          # uniquement des lettres et des chiffres
        manque.append("un caractère spécial (ni lettre ni chiffre, par exemple ! ? @ # - _)")
    if manque:
        return f"Doit contenir au moins {' et '.join(manque)}."
    bas, racine, email = mot_de_passe.lower(), _racine(mot_de_passe), email.lower()
    personnel = {email, email.partition("@")[0], nom.lower()} - {""}
    if (racine in MOTS_DE_PASSE_COURANTS or len(set(bas)) < 5
            or bas in personnel or racine in personnel):
        return "Mot de passe trop simple ou trop courant."
    return None


def _verifier_mot_de_passe(empreinte, mot_de_passe):
    """Compare le mot de passe à l'empreinte du compte.

    Si le compte n'existe pas (empreinte None), une empreinte factice est
    tout de même calculée : le temps de réponse ne révèle pas quelles
    adresses ont un compte.
    """
    global _empreinte_factice
    if empreinte is None:
        if _empreinte_factice is None:
            _empreinte_factice = generate_password_hash(secrets.token_hex(16))
        check_password_hash(_empreinte_factice, mot_de_passe)
        return False
    return check_password_hash(empreinte, mot_de_passe)


def _reponse_session(utilisateur, version):
    return {
        "jeton": creer_jeton(utilisateur["id"], version),
        "expire_dans_s": current_app.config["DUREE_JETON_S"],
        "utilisateur": utilisateur,
    }


# --- routes -------------------------------------------------------------

@bp.post("/auth/inscription")
def inscription():
    """Crée un compte « membre ». Selon la configuration, le compte est
    utilisable tout de suite ou doit être activé par un administrateur."""
    mode = current_app.config["INSCRIPTION"]
    if mode == "fermee":
        raise ErreurAPI(403, "Les inscriptions sont fermées.")

    v = Validateur(corps_json(), ("nom", "email", "mot_de_passe"))
    nom = v.texte("nom", 100, obligatoire=True)
    email = (v.texte("email", 255, obligatoire=True) or "").lower()
    if email and not EMAIL.match(email):
        v.erreur("email", "Adresse e-mail invalide.")
    mot_de_passe = v.donnees.get("mot_de_passe")
    if message := controler_mot_de_passe(mot_de_passe, email, nom or ""):
        v.erreur("mot_de_passe", message)
    v.verifier()

    actif = mode == "ouverte"
    compte = {"_id": prochain_id("utilisateurs"), "nom": nom, "email": email,
              "mot_de_passe": generate_password_hash(mot_de_passe), "role": "membre",
              "actif": actif, "version_jeton": 0, "derniere_connexion": None,
              "date_creation": maintenant()}
    try:
        get_db().utilisateurs.insert_one(compte)
    except DuplicateKeyError:       # index unique sur l'adresse
        raise ErreurAPI(409, "Un compte existe déjà avec cette adresse e-mail.") from None
    utilisateur = utilisateur_json(compte)
    journaliser("inscription", cible=email, utilisateur=utilisateur,
                details=None if actif else "en attente de validation")
    if not actif:
        return {"utilisateur": utilisateur, "en_attente": True}, 201
    return {**_reponse_session(utilisateur, 0), "en_attente": False}, 201


@bp.post("/auth/connexion")
def connexion():
    """Vérifie les identifiants et renvoie un jeton.

    Après MAX_ECHECS_CONNEXION échecs en FENETRE_ECHECS_S secondes pour une
    même adresse, les tentatives sont refusées (429) jusqu'à ce que la plus
    ancienne sorte de la fenêtre. Le comptage porte sur l'adresse saisie,
    qu'un compte existe ou non, pour ne rien révéler.

    La tentative est enregistrée avant d'être comptée : des requêtes envoyées
    en même temps se voient les unes les autres, si bien qu'au plus
    MAX_ECHECS_CONNEXION mots de passe sont vérifiés par fenêtre, même en
    rafale. Une tentative refusée (429) est retirée aussitôt : elle ne
    prolonge pas le verrouillage.
    """
    refus = ErreurAPI(401, "Adresse e-mail ou mot de passe incorrect.")
    donnees = corps_json()
    email, mot_de_passe = donnees.get("email"), donnees.get("mot_de_passe")
    if not isinstance(email, str) or not isinstance(mot_de_passe, str):
        raise refus
    email = email.strip().lower()
    if len(email) > 255 or not EMAIL.match(email) or len(mot_de_passe) > MOT_DE_PASSE_MAX:
        raise refus

    db = get_db()
    fenetre = timedelta(seconds=current_app.config["FENETRE_ECHECS_S"])
    instant = maintenant()
    db.tentatives_connexion.delete_many({"date_tentative": {"$lt": instant - fenetre}})
    tentative = db.tentatives_connexion.insert_one({"email": email, "date_tentative": instant}).inserted_id
    rang = db.tentatives_connexion.count_documents({"email": email})
    if rang > current_app.config["MAX_ECHECS_CONNEXION"]:
        db.tentatives_connexion.delete_one({"_id": tentative})
        premier = db.tentatives_connexion.find_one({"email": email}, sort=[("date_tentative", 1)])
        attente = 1
        if premier is not None:
            attente = max(1, math.ceil((premier["date_tentative"] + fenetre - instant).total_seconds()))
        raise ErreurAPI(429, f"Trop de tentatives. Réessayez dans {math.ceil(attente / 60)} min.",
                        entetes={"Retry-After": str(attente)})

    compte = db.utilisateurs.find_one({"email": email})
    if not _verifier_mot_de_passe(compte and compte["mot_de_passe"], mot_de_passe):
        journaliser("connexion_echec", cible=email, utilisateur=None)   # la tentative reste comptée
        raise refus
    if not compte["actif"]:
        db.tentatives_connexion.delete_one({"_id": tentative})          # bon mot de passe : pas un échec
        raise ErreurAPI(403, "Ce compte est en attente de validation ou a été désactivé.")

    db.tentatives_connexion.delete_many({"email": email})
    db.utilisateurs.update_one({"_id": compte["_id"]}, {"$set": {"derniere_connexion": instant}})
    compte["derniere_connexion"] = instant
    utilisateur = utilisateur_json(compte)
    journaliser("connexion", utilisateur=utilisateur)
    return _reponse_session(utilisateur, compte["version_jeton"])


@bp.get("/auth/moi")
@connexion_requise
def moi():
    return {"utilisateur": g.utilisateur}


@bp.patch("/auth/moi")
@connexion_requise
def modifier_profil():
    v = Validateur(corps_json(), ("nom",))
    nom = v.texte("nom", 100, obligatoire=True)
    v.verifier()
    compte = get_db().utilisateurs.find_one_and_update(
        {"_id": g.utilisateur["id"]}, {"$set": {"nom": nom}},
        projection=PROJECTION_UTILISATEUR, return_document=ReturnDocument.AFTER)
    return {"utilisateur": utilisateur_json(compte)}


@bp.post("/auth/mot-de-passe")
@connexion_requise
def changer_mot_de_passe():
    """Change le mot de passe, révoque tous les jetons émis et en renvoie un nouveau."""
    donnees = corps_json()
    v = Validateur(donnees, ("ancien", "nouveau"))
    ancien, nouveau = donnees.get("ancien"), donnees.get("nouveau")
    utilisateurs = get_db().utilisateurs
    empreinte = utilisateurs.find_one({"_id": g.utilisateur["id"]}, {"mot_de_passe": 1})["mot_de_passe"]
    if (not isinstance(ancien, str) or len(ancien) > MOT_DE_PASSE_MAX
            or not check_password_hash(empreinte, ancien)):
        v.erreur("ancien", "Mot de passe actuel incorrect.")
    if message := controler_mot_de_passe(nouveau, g.utilisateur["email"], g.utilisateur["nom"]):
        v.erreur("nouveau", message)
    elif nouveau == ancien:
        v.erreur("nouveau", "Le nouveau mot de passe doit être différent de l'ancien.")
    v.verifier()

    compte = utilisateurs.find_one_and_update(
        {"_id": g.utilisateur["id"]},
        {"$set": {"mot_de_passe": generate_password_hash(nouveau)}, "$inc": {"version_jeton": 1}},
        projection={"version_jeton": 1}, return_document=ReturnDocument.AFTER)
    journaliser("mot_de_passe_modifie")
    return _reponse_session(g.utilisateur, compte["version_jeton"])


@bp.post("/auth/deconnexion")
@connexion_requise
def deconnexion():
    """Révoque tous les jetons du compte : le jeton présenté cesse de fonctionner."""
    get_db().utilisateurs.update_one({"_id": g.utilisateur["id"]}, {"$inc": {"version_jeton": 1}})
    journaliser("deconnexion")
    return "", 204
