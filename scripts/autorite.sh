#!/bin/sh
# Mode HTTPS : copie le certificat racine de l'autorité de certification interne
# de Caddy dans autorite-videotheque.crt. Installé comme autorité de confiance
# sur un poste, ce fichier fait accepter le site sans avertissement par les
# navigateurs de ce poste. Il ne contient aucun secret : la clé privée de
# l'autorité reste dans le volume caddy_data.
# Usage : scripts/autorite.sh        (le proxy doit être démarré)
set -eu
cd "$(dirname "$0")/.."

fichier=autorite-videotheque.crt
docker compose -f docker-compose.yml -f docker-compose.https.yml \
    cp proxy:/data/caddy/pki/authorities/local/root.crt "$fichier"
echo "Certificat racine écrit dans $fichier."

# Empreintes à comparer avec celles qu'affiche le poste au moment d'installer
# le fichier : elles prouvent qu'il n'a pas été modifié en route.
if command -v openssl >/dev/null 2>&1; then
    openssl x509 -in "$fichier" -noout -subject -enddate
    openssl x509 -in "$fichier" -noout -fingerprint -sha256
    openssl x509 -in "$fichier" -noout -fingerprint -sha1
fi
