#!/bin/sh
# Sauvegarde la base dans sauvegardes/videotheque-AAAAMMJJ-HHMMSS.archive.gz
# (archive compressée de mongodump). La pile doit être démarrée.
# Usage : scripts/sauvegarde.sh
set -eu
cd "$(dirname "$0")/.."

umask 077                       # fichiers lisibles par leur seul propriétaire
mkdir -p sauvegardes
chmod 700 sauvegardes           # les sauvegardes contiennent des données personnelles
fichier="sauvegardes/videotheque-$(date +%Y%m%d-%H%M%S).archive.gz"

# Le mot de passe passe par un fichier temporaire du conteneur, jamais par la
# ligne de commande (visible dans la liste des processus). Le journal de
# mongodump n'est affiché qu'en cas d'échec.
if ! docker compose exec -T db sh -c '
    umask 077; config=$(mktemp); journal=$(mktemp)
    printf "password: %s\n" "$MONGO_INITDB_ROOT_PASSWORD" > "$config"
    mongodump --config "$config" --username "$MONGO_INITDB_ROOT_USERNAME" \
              --authenticationDatabase admin --db videotheque --archive --gzip 2> "$journal"
    code=$?
    [ $code -eq 0 ] || cut -f2- "$journal" >&2
    rm -f "$config" "$journal"; exit $code' > "$fichier"; then
    rm -f "$fichier"
    echo "Échec de la sauvegarde." >&2
    exit 1
fi
echo "Sauvegarde écrite dans $fichier ($(wc -c < "$fichier") octets)."
