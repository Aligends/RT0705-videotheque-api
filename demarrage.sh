#!/bin/sh
# Démarrage d'un conteneur Flask de la vidéothèque (API ou site).
# Si INIT_FLASK est définie, lance d'abord cette commande de l'application :
# pour l'API, « init-admin » crée l'administrateur initial s'il n'existe pas
# encore (ADMIN_EMAIL, ADMIN_MOT_DE_PASSE). Lance ensuite le serveur.
set -e
if [ -n "${INIT_FLASK:-}" ]; then
    flask --app app "$INIT_FLASK"
fi
exec "$@"
