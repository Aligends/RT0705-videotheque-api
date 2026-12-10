#!/bin/sh
# Restaure la base à partir d'une sauvegarde produite par scripts/sauvegarde.sh.
# ATTENTION : le contenu actuel de la base est remplacé.
# Usage : scripts/restauration.sh sauvegardes/videotheque-AAAAMMJJ-HHMMSS.archive.gz
set -eu
fichier="${1:?Usage : scripts/restauration.sh <fichier.archive.gz>}"
[ -r "$fichier" ] || { echo "Fichier illisible : $fichier" >&2; exit 1; }
fichier="$(cd "$(dirname "$fichier")" && pwd)/$(basename "$fichier")"
cd "$(dirname "$0")/.."

# Une archive de mongodump --gzip commence par la signature gzip (1f 8b).
# Les sauvegardes .dump de l'ancienne version (PostgreSQL) sont refusées ici,
# avant que l'API et le site soient arrêtés.
if [ "$(od -An -tx1 -N2 "$fichier" | tr -d ' \n')" != "1f8b" ]; then
    echo "Ce fichier n'est pas une sauvegarde MongoDB produite par scripts/sauvegarde.sh." >&2
    if [ "$(head -c 5 "$fichier")" = "PGDMP" ]; then
        echo "C'est une sauvegarde de l'ancienne version (PostgreSQL) : elle ne peut pas être" >&2
        echo "restaurée dans MongoDB. Pour reprendre un catalogue, utilisez l'export JSON du site." >&2
    fi
    exit 1
fi

printf 'Remplacer le contenu de la base par %s ? [o/N] ' "$fichier"
read -r reponse
[ "$reponse" = "o" ] || { echo "Abandon."; exit 1; }

docker compose stop api web
# mongorestore n'a pas de transaction sur un serveur seul : si une étape échoue,
# la base peut être incomplète, et l'API et le site restent arrêtés.
echec() {
    echo "Échec de la restauration : la base peut être incomplète." >&2
    echo "L'API et le site restent arrêtés. Relancez la restauration, ou redémarrez-les" >&2
    echo "tels quels : docker compose start api web" >&2
}
trap echec EXIT
# --drop : chaque collection de la sauvegarde remplace celle de la base.
# Le journal de mongorestore n'est affiché en entier qu'en cas d'échec.
docker compose exec -T db sh -c '
    umask 077; config=$(mktemp); journal=$(mktemp)
    printf "password: %s\n" "$MONGO_INITDB_ROOT_PASSWORD" > "$config"
    mongorestore --config "$config" --username "$MONGO_INITDB_ROOT_USERNAME" \
                 --authenticationDatabase admin --nsInclude "videotheque.*" --drop \
                 --archive --gzip 2> "$journal"
    code=$?
    if [ $code -eq 0 ]; then tail -n 1 "$journal" | cut -f2-; else cut -f2- "$journal" >&2; fi
    rm -f "$config" "$journal"; exit $code' < "$fichier"
# Une sauvegarde plus ancienne que le code est remise à niveau avant de relancer l'API.
docker compose run --rm migration
docker compose start api web
trap - EXIT
echo "Base restaurée."
