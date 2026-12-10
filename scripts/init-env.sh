#!/bin/sh
# Crée le fichier .env avec des secrets aléatoires.
# S'il existe déjà, ajoute seulement les secrets qui lui manquent (par exemple
# MONGO_ROOT_PASSWORD, apparu avec le passage à MongoDB) : une valeur déjà
# présente n'est jamais modifiée.
# Usage : scripts/init-env.sh
set -eu
cd "$(dirname "$0")/.."

# alea N : N octets aléatoires, écrits en hexadécimal
alea() { head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; }
# Mot de passe de l'administrateur : quatre groupes hexadécimaux séparés par
# des tirets, qui comptent comme caractères spéciaux. Le tirage recommence
# dans le cas, rarissime, où il ne contient aucun chiffre.
mot_de_passe_admin() {
    while :; do
        mdp="$(alea 3)-$(alea 3)-$(alea 3)-$(alea 3)"
        case $mdp in *[0-9]*) echo "$mdp"; return ;; esac
    done
}

umask 077       # fichiers lisibles par leur seul propriétaire

if [ -e .env ]; then
    # completer NOM VALEUR : donne VALEUR à NOM si .env ne lui en donne aucune.
    completer() {
        if grep -q "^$1=." .env; then
            return 1
        fi
        if grep -q "^$1=" .env; then        # ligne présente mais vide
            awk -v nom="$1" -v valeur="$2" \
                'index($0, nom "=") == 1 { print nom "=" valeur; next } { print }' .env > .env.nouveau
            mv .env.nouveau .env
        else
            printf '%s=%s\n' "$1" "$2" >> .env
        fi
        echo "Ajouté à .env : $1"
    }
    ajouts=0
    completer MONGO_ROOT_PASSWORD "$(alea 24)" && ajouts=$((ajouts + 1))
    completer API_DB_PASSWORD "$(alea 24)" && ajouts=$((ajouts + 1))
    completer API_SECRET_KEY "$(alea 32)" && ajouts=$((ajouts + 1))
    completer WEB_SECRET_KEY "$(alea 32)" && ajouts=$((ajouts + 1))
    completer ADMIN_EMAIL "admin@videotheque.local" && ajouts=$((ajouts + 1))
    nouveau_admin="$(mot_de_passe_admin)"
    if completer ADMIN_MOT_DE_PASSE "$nouveau_admin"; then
        ajouts=$((ajouts + 1))
        echo "Mot de passe de l'administrateur : $nouveau_admin"
    fi
    if grep -q "^POSTGRES_PASSWORD=" .env; then
        echo "POSTGRES_PASSWORD ne sert plus depuis le passage à MongoDB : cette ligne peut être supprimée."
    fi
    [ "$ajouts" -gt 0 ] || echo ".env est complet : rien n'est modifié."
    exit 0
fi

admin="$(mot_de_passe_admin)"
cat > .env <<FIN
# Généré par scripts/init-env.sh. Ne pas committer, ne pas partager.
MONGO_ROOT_PASSWORD=$(alea 24)
API_DB_PASSWORD=$(alea 24)
API_SECRET_KEY=$(alea 32)
WEB_SECRET_KEY=$(alea 32)

ADMIN_EMAIL=admin@videotheque.local
ADMIN_MOT_DE_PASSE=$admin

INSCRIPTION=validation
DONNEES_DEMO=1
WEB_PORT=8080
NOM_DU_SITE=localhost
# Mode HTTPS : décommenter (voir le README).
#COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml
FIN

cat <<FIN
Fichier .env créé.

Compte administrateur du site (créé au premier démarrage) :
    adresse      : admin@videotheque.local
    mot de passe : $admin
Changez ce mot de passe depuis la page « Mon compte » après la première connexion.

Lancement : docker compose up -d --build
FIN
