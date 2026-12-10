"""Configuration de gunicorn, le serveur WSGI des deux conteneurs Flask.

Chaque conteneur choisit son nombre de processus et de fils d'exécution
(GUNICORN_PROCESSUS, GUNICORN_FILS) et son chemin de santé (CHEMIN_SANTE)
dans docker-compose.yml.
"""
import logging
import os

bind = "0.0.0.0:5000"
workers = int(os.environ.get("GUNICORN_PROCESSUS", "1"))
threads = int(os.environ.get("GUNICORN_FILS", "8"))
# Le système de fichiers du conteneur est en lecture seule : les fichiers de
# travail de gunicorn vont en mémoire et son canal de commande est désactivé.
worker_tmp_dir = "/dev/shm"
control_socket_disable = True
# Journal des requêtes sur la sortie standard (docker compose logs api / web).
accesslog = "-"

CHEMIN_SANTE = os.environ.get("CHEMIN_SANTE", "/sante")


class _SansControleDeSante(logging.Filter):
    """Le contrôle de santé de Docker passe toutes les dix secondes : il n'est pas journalisé."""

    def filter(self, record):
        return f" {CHEMIN_SANTE} " not in record.getMessage()


logging.getLogger("gunicorn.access").addFilter(_SansControleDeSante())
