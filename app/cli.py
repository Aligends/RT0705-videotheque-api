"""Commandes d'administration : flask --app app <commande>."""
import os
import time

import click
import pymongo
from pymongo.errors import ConnectionFailure, DuplicateKeyError, PyMongoError
from werkzeug.security import generate_password_hash

from .audit import journaliser
from .auth import EMAIL, controler_mot_de_passe
from .db import get_db, maintenant, prochain_id


def _attendre_la_base(essais=15):
    """La base peut démarrer après l'API : on patiente jusqu'à 30 secondes."""
    db = get_db()
    for essai in range(essais):
        try:
            with pymongo.timeout(1):
                db.command("ping")
            return db
        except PyMongoError as e:
            if not (isinstance(e, ConnectionFailure) or e.timeout) or essai == essais - 1:
                raise
            time.sleep(1)


@click.command("init-admin")
def init_admin():
    """Crée le premier administrateur à partir de ADMIN_EMAIL et ADMIN_MOT_DE_PASSE.

    Sans effet si ces variables sont absentes ou si le compte existe déjà :
    la commande peut donc être relancée à chaque démarrage du conteneur, et
    un mot de passe changé depuis le site n'est jamais écrasé. Le mot de passe
    n'est contrôlé qu'au moment de créer le compte : un compte créé avant un
    durcissement de la règle n'empêche pas l'API de démarrer.
    """
    email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    mot_de_passe = os.environ.get("ADMIN_MOT_DE_PASSE", "")
    if not email or not mot_de_passe:
        click.echo("ADMIN_EMAIL ou ADMIN_MOT_DE_PASSE absent : aucun administrateur créé.")
        return
    if not EMAIL.match(email):
        raise click.ClickException("ADMIN_EMAIL n'est pas une adresse e-mail valide.")

    db = _attendre_la_base()
    if db.utilisateurs.find_one({"email": email}, {"_id": 1}) is None:
        if message := controler_mot_de_passe(mot_de_passe, email):
            raise click.ClickException(f"ADMIN_MOT_DE_PASSE refusé : {message}")
        compte = {"_id": prochain_id("utilisateurs"), "nom": "Administrateur", "email": email,
                  "mot_de_passe": generate_password_hash(mot_de_passe), "role": "admin",
                  "actif": True, "version_jeton": 0, "derniere_connexion": None,
                  "date_creation": maintenant()}
        try:
            db.utilisateurs.insert_one(compte)
        except DuplicateKeyError:       # créé au même instant par un autre conteneur
            compte = None
        if compte:
            journaliser("inscription", cible=email, utilisateur={"id": compte["_id"], "nom": compte["nom"]},
                        details="administrateur créé au démarrage")
            click.echo(f"Administrateur {email} créé.")
            return
    click.echo(f"Le compte {email} existe déjà : rien n'est modifié.")


@click.command("mot-de-passe")
@click.argument("email")
def reinitialiser_mot_de_passe(email):
    """Remplace le mot de passe du compte EMAIL (mot de passe oublié).

    Le compte est réactivé et tous ses jetons sont révoqués.
    """
    email = email.strip().lower()
    db = _attendre_la_base()
    compte = db.utilisateurs.find_one({"email": email}, {"nom": 1})
    if compte is None:
        raise click.ClickException(f"Aucun compte pour {email}.")
    mot_de_passe = click.prompt("Nouveau mot de passe", hide_input=True, confirmation_prompt=True)
    if message := controler_mot_de_passe(mot_de_passe, email, compte["nom"]):
        raise click.ClickException(message)
    db.utilisateurs.update_one(
        {"_id": compte["_id"]},
        {"$set": {"mot_de_passe": generate_password_hash(mot_de_passe), "actif": True},
         "$inc": {"version_jeton": 1}})
    db.tentatives_connexion.delete_many({"email": email})
    journaliser("mot_de_passe_modifie", cible=email, utilisateur=None,
                details="réinitialisé en ligne de commande")
    click.echo(f"Mot de passe de {email} modifié.")


def init_app(app):
    app.cli.add_command(init_admin)
    app.cli.add_command(reinitialiser_mot_de_passe)
