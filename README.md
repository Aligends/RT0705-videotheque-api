# RT0705 – Vidéothèque : API REST

Tiers d'accès aux données de l'application de gestion de vidéothèque (projet RT0705).
API REST en Python / Flask : elle reçoit et renvoie du **JSON**, et stocke les
données dans **MongoDB**, sous forme de documents BSON (du JSON binaire). Ce
dépôt porte aussi l'orchestration Docker de l'application complète.

| Dépôt | Tiers |
|---|---|
| `RT0705-videotheque-serveur` | présentation (site web Flask / Jinja) |
| `RT0705-videotheque-api` (celui-ci) | accès aux données (API REST), orchestration, scripts |
| `RT0705-videotheque-data-base` | stockage (MongoDB : collections, validateurs, comptes, données de démonstration) |

```
navigateur --HTTP(S)--> site web --JSON/HTTP--> API REST --BSON--> MongoDB
```

## Démarrage

Cloner les trois dépôts côte à côte, puis, depuis ce dépôt :

```bash
scripts/init-env.sh
```

```bash
docker compose up -d --build
```

Le premier script crée le fichier `.env` avec des secrets aléatoires et affiche
le mot de passe de l'administrateur (`admin@videotheque.local`). Il n'existe
aucun mot de passe par défaut : sans `.env`, `docker compose` refuse de démarrer.

- site web : <http://localhost:8080>
- API : <http://localhost:5001/api/v1> (depuis la machine hôte uniquement)

Tout arrêter en conservant les données, ou en les effaçant :

```bash
docker compose down
```

```bash
docker compose down -v
```

### Si le téléchargement des images échoue

La construction télécharge d'abord les images de base `mongo:8.0` et
`python:3.12-slim` depuis Docker Hub. Une erreur `failed to resolve source
metadata ... lookup ... i/o timeout` vient du DNS de la machine, pas du projet.
Une image de base déjà présente sur la machine n'est pas retéléchargée : il
suffit de la télécharger avant, puis de relancer la construction.

```bash
docker pull mongo:8.0
```

```bash
docker pull python:3.12-slim
```

Si le serveur de téléchargement de Docker Hub reste injoignable, les mêmes
images se récupèrent sur le miroir tenu par Google, puis reçoivent le nom
attendu par les Dockerfile :

```bash
docker pull mirror.gcr.io/library/mongo:8.0 && docker tag mirror.gcr.io/library/mongo:8.0 mongo:8.0
```

```bash
docker pull mirror.gcr.io/library/python:3.12-slim && docker tag mirror.gcr.io/library/python:3.12-slim python:3.12-slim
```

La construction installe ensuite les dépendances Python : la machine doit
aussi joindre `pypi.org` et `files.pythonhosted.org`. Le mode HTTPS utilise en
plus l'image `caddy:2-alpine`.

## Conteneurs

| Conteneur | Image | Rôle |
|---|---|---|
| `db` | `rt0705-videotheque-db` (`mongo:8.0` + collections, dépôt de la base) | stockage MongoDB, sur un réseau interne jamais publié |
| `migration` | la même image que `db` | met la base au niveau du code à chaque lancement, puis s'arrête |
| `api` | `rt0705-videotheque-flask` | API REST : code de `app/` de ce dépôt |
| `web` | `rt0705-videotheque-flask` | site web : code de `app/` du dépôt serveur |

Les deux serveurs Flask instancient **la même image utilisateur**, décrite par
le `Dockerfile` de ce dépôt : Python 3, Flask, gunicorn, les bibliothèques des
deux serveurs et l'arborescence d'une application Flask (`/srv/app`, avec
`templates/` et `static/`). Le code n'est pas copié dans l'image : chaque
conteneur reçoit le dossier `app/` de son dépôt par un **volume partagé avec
l'hôte**, monté en lecture seule. Une modification du code sur l'hôte est vue
par le conteneur ; il suffit de le relancer (`docker compose restart api` ou
`web`), ou rien du tout en mode développement.

L'image se construit avec `docker compose build` : elle lit les dépendances
de l'API dans `requirements.txt` et celles du site dans le `requirements.txt`
du dépôt serveur (contexte de construction supplémentaire `serveur`).

## Trois façons de lancer l'application

| Mode | Commande | Ce qui change |
|---|---|---|
| TP (défaut) | `docker compose up -d --build` | site en HTTP sur le port 8080, API sur `127.0.0.1:5001`, pages de test du TP sous `/tp` |
| HTTPS | `docker compose -f docker-compose.yml -f docker-compose.https.yml up -d --build` | un proxy Caddy chiffre les échanges (ports 80 et 443) ; ni le site ni l'API ne sont publiés directement |
| Développement | `docker compose -f docker-compose.yml -f docker-compose.override.yml -f docker-compose.dev.yml up --build` | serveur Flask avec débogueur et rechargement à chaud, inscriptions ouvertes, pages de test `/tp` |

Le mode développement ne doit servir que sur une machine de développement : le
débogueur de Flask permet d'exécuter du code sur le serveur.

### Mode HTTPS et certificats auto-signés

Deux lignes à la fin de `.env` suffisent (elles remplacent une valeur plus
haut) : l'adresse tapée dans le navigateur, et les fichiers Compose à charger.
Toutes les commandes `docker compose` et les scripts visent alors ce mode, sans
répéter les `-f`.

```
NOM_DU_SITE=192.168.1.20
COMPOSE_FILE=docker-compose.yml:docker-compose.https.yml
```

Puis `docker compose up -d --build --wait` : le site répond sur
`https://192.168.1.20`, et le port 80 redirige vers HTTPS. Ni le site ni l'API
ne sont plus publiés directement : le script curl et la démonstration de l'API
(port 5001) se font en mode TP.

Au premier démarrage, Caddy crée sa propre autorité de certification : un
certificat racine auto-signé, valable 10 ans, signe un certificat intermédiaire
(7 jours), qui signe celui du site (12 heures). Les deux derniers sont
renouvelés automatiquement. Tant que la racine n'est pas installée sur un poste,
le navigateur de ce poste affiche un avertissement. Pour l'installer :

1. `scripts/autorite.sh` écrit la racine dans `autorite-videotheque.crt` et
   affiche ses empreintes. Ce fichier ne contient aucun secret : la clé privée
   de l'autorité reste dans le volume `caddy_data` ;
2. copier le fichier sur le poste (`scp`, clé USB), vérifier que l'empreinte
   affichée à l'installation est la même, puis l'installer comme autorité de
   confiance :

| Poste | Installation |
|---|---|
| Windows (Edge, Chrome) | double-clic sur le fichier, « Installer le certificat », Utilisateur actuel, magasin « Autorités de certification racines de confiance » |
| Firefox | Paramètres, Vie privée et sécurité, « Afficher les certificats », Autorités, Importer, cocher « Confirmer cette AC pour identifier des sites web » |
| macOS | Trousseaux d'accès, importer dans « Système », puis « Toujours approuver » |
| Linux (système, curl) | `sudo cp autorite-videotheque.crt /usr/local/share/ca-certificates/` puis `sudo update-ca-certificates` |
| Android | Paramètres, Sécurité, Chiffrement et identifiants, Installer un certificat, Certificat CA (chemin variable selon le fabricant) |

La racine vit dans le volume `caddy_data` : changer `NOM_DU_SITE` ou recréer
les conteneurs ne demande pas de la réinstaller, mais `docker compose down -v`
la détruit, et une nouvelle autorité serait à installer sur chaque poste. Avec
un vrai nom de domaine joignable depuis Internet, supprimer la ligne
`tls internal` du `Caddyfile` : Caddy obtient alors un certificat reconnu.

Pour revenir au mode TP : retirer la ligne `COMPOSE_FILE` de `.env`, puis
`docker compose up -d --remove-orphans` (le proxy est arrêté et supprimé).

## Comptes et droits

| Profil | Droits |
|---|---|
| Visiteur | consulter les films, les avis, les genres et les statistiques |
| Membre | ajouter des films, modifier ou supprimer les siens, donner son avis, gérer les prêts, exporter le catalogue |
| Administrateur | tout modifier, importer un catalogue, gérer les comptes, lire le journal d'audit |

Par défaut (`INSCRIPTION=validation`), un compte créé depuis le site reste en
attente jusqu'à ce qu'un administrateur l'active (page « Comptes »).
`INSCRIPTION=ouverte` rend les comptes utilisables tout de suite,
`INSCRIPTION=fermee` interdit les inscriptions.

Mot de passe oublié (la commande demande le nouveau mot de passe) :

```bash
docker compose exec api flask --app app mot-de-passe adresse@exemple.fr
```

## Utiliser l'API

La référence complète (routes, droits, formats JSON, erreurs) est dans
[`docs/api.md`](docs/api.md).

```bash
curl "http://localhost:5001/api/v1/films?q=nolan&tri=note&ordre=desc"
```

Les écritures demandent un jeton, obtenu à la connexion :

```bash
curl -X POST http://localhost:5001/api/v1/auth/connexion \
     -H 'Content-Type: application/json' \
     -d '{"email": "admin@videotheque.local", "mot_de_passe": "<mot de passe>"}'
```

```bash
curl -X POST http://localhost:5001/api/v1/films \
     -H 'Content-Type: application/json' -H 'Authorization: Bearer <jeton>' \
     -d '{"titre": "Alien", "annee": 1979, "support": "physique", "genres": ["Science-fiction"]}'
```

## Créer le fichier de la vidéothèque

Le fichier de la vidéothèque peut être écrit à la main, au format d'échange
décrit dans [`docs/api.md`](docs/api.md) (celui de `GET /export`), ou créé par
`scripts/videotheque_wikidata.py`, une fonction qui exploite des appels
externes : pour chaque titre, elle interroge l'API publique de Wikidata (REST,
réponses JSON) et en tire le titre, le titre original, l'année, le
réalisateur, la durée, les genres, l'article Wikipédia et la bande-annonce.
Elle ne dépend que de Python 3 ; une année entre parenthèses départage les
homonymes.

```bash
python3 scripts/videotheque_wikidata.py "Alien (1979)" "Le Voyage de Chihiro" "Les Sept Samouraïs" --format DVD -o videotheque.json
```

Le fichier s'importe ensuite par la page « Importer » du site (administrateur)
ou directement par l'API ; un film déjà présent (même titre, même année, même
support) est ignoré :

```bash
curl -X POST http://localhost:5001/api/v1/import \
     -H 'Content-Type: application/json' -H 'Authorization: Bearer <jeton administrateur>' \
     --data-binary @videotheque.json
```

Chaque appel à Wikidata a un délai d'attente de 15 secondes. Si Wikidata
refuse temporairement (429, 503), le script attend le délai demandé puis
réessaie, et abandonne après quatre essais.

## Sécurité

| Sujet | Mesure |
|---|---|
| Secrets | aucun secret dans le code ni valeur par défaut ; `.env` généré, lisible par son seul propriétaire ; l'API refuse de démarrer sans clé d'au moins 32 caractères |
| Mots de passe | empreinte scrypt ; 10 caractères au minimum, dont au moins un chiffre et un caractère spécial ; mots de passe courants refusés, même complétés de chiffres ou de symboles (`Motdepasse123!`), comme ceux qui reprennent l'adresse ou le nom |
| Connexion | verrouillage de l'adresse après 5 échecs en 15 minutes ; même réponse et même temps de calcul que le compte existe ou non |
| Jetons | signés HMAC-SHA256, valables 4 h, révoqués à la déconnexion, au changement de mot de passe ou de rôle, à la désactivation |
| Droits | rôles vérifiés par l'API à chaque requête ; un membre ne modifie que ses films ; prêts et emplacements réservés aux utilisateurs connectés |
| Entrées | liste blanche des champs, types et longueurs contrôlés ; les filtres MongoDB sont construits par l'API, jamais repris de la requête (un objet comme `{"$ne": null}` à la place d'un texte est refusé) ; 1 Mo au plus par requête |
| Base | l'API utilise un compte MongoDB sans droit de structure ; un validateur JSON Schema contrôle chaque document écrit ; journal d'audit en ajout seul ; 5 secondes au plus par opération ; aucun JavaScript exécuté par MongoDB (`--noscripting`) |
| Conteneurs | utilisateur non root, système de fichiers en lecture seule, aucune capacité Linux, base sur un réseau interne non publié |
| Traçabilité | journal d'audit des opérations sensibles et des échecs de connexion |

## Exploitation

Sauvegarder la base (fichier dans `sauvegardes/`), puis la restaurer :

```bash
scripts/sauvegarde.sh
```

```bash
scripts/restauration.sh sauvegardes/videotheque-AAAAMMJJ-HHMMSS.archive.gz
```

Journaux des services :

```bash
docker compose logs -f api web
```

### Mettre à jour une installation

Depuis ce dépôt, récupérer les commits des trois dépôts puis reconstruire les
images. La base et ses données sont conservées : à chaque lancement, le service
`migration` la met au niveau du code avant de démarrer l'API (validateurs et
index des collections, droits du compte de l'API, données de démonstration
complétées, sans rien effacer ni dupliquer).

```bash
for d in ../RT0705-videotheque-*; do git -C "$d" pull --ff-only; done
```

```bash
docker compose up -d --build --wait
```

Vérifier le résultat : le journal du service `migration` se termine par
« Base à jour. », et la base de démonstration compte au moins 60 films (la
seconde commande affiche ce nombre ; elle demande le mot de passe
`MONGO_ROOT_PASSWORD` du fichier `.env`).

```bash
docker compose logs migration
```

```bash
docker compose exec db mongosh -u videotheque --authenticationDatabase admin videotheque --quiet --eval "db.films.countDocuments()"
```

Les versions antérieures construisaient une image par serveur Flask
(`rt0705-videotheque-api` et `rt0705-videotheque-web`). Elles ne servent plus
depuis l'image commune `rt0705-videotheque-flask` et peuvent être supprimées :

```bash
docker image rm rt0705-videotheque-api rt0705-videotheque-web
```

Pour repartir au contraire d'une base neuve (ce qui **efface** son contenu),
sauvegarder d'abord avec `scripts/sauvegarde.sh`, puis `docker compose down -v`
et `docker compose up -d --build --wait`. En mode HTTPS, `down -v` détruit aussi
l'autorité de certification ; pour ne vider que la base, utiliser
`docker compose down` puis `docker volume rm rt0705-videotheque-api_mongo_data`.
Une sauvegarde restaurée avec `scripts/restauration.sh` est remise à niveau de
la même façon.

### Passer d'une installation PostgreSQL à MongoDB

Les versions précédentes stockaient les données dans PostgreSQL. Ces données ne
sont pas converties : après la mise à jour, l'application démarre sur une base
MongoDB neuve (avec la démonstration si `DONNEES_DEMO=1`). Pour garder le
catalogue :

1. avant la mise à jour, l'exporter depuis le site : bouton « Exporter (JSON) »
   de la page des films ;
2. récupérer les commits des trois dépôts (commande ci-dessus), puis compléter
   `.env` : le script y ajoute `MONGO_ROOT_PASSWORD` sans modifier les autres
   valeurs (la ligne `POSTGRES_PASSWORD` ne sert plus) ;

   ```bash
   scripts/init-env.sh
   ```

3. reconstruire et relancer : `docker compose up -d --build --wait` ;
4. se connecter en administrateur, avec le mot de passe `ADMIN_MOT_DE_PASSE` de
   `.env` (le compte est recréé au démarrage), puis importer le fichier :
   bouton « Importer » de la page des films.

L'export ne contient que les films et leurs genres : les autres comptes, les
avis, les prêts et le journal ne sont pas repris. Les anciennes sauvegardes
`.dump` ne se restaurent pas dans MongoDB (`scripts/restauration.sh` les
refuse). Une fois la nouvelle version vérifiée, l'ancien volume PostgreSQL peut
être supprimé :

```bash
docker volume rm rt0705-videotheque-api_db_data
```

## Tests

Script curl : 57 appels sur l'application lancée, avec vérification des codes
HTTP. Il crée puis supprime ses propres données.

```bash
scripts/test_api.sh
```

Parcours complet du site dans un navigateur (60 contrôles en mode TP, 58 en
mode HTTPS, qui ne sert pas les pages `/tp`), sur une base
neuve ; demande Node.js et Playwright, voir l'en-tête du fichier :

```bash
node tests/navigateur/parcours.js http://localhost:8080 "<mot de passe admin>" /tmp/captures
```

Tests automatiques (pytest, 48 tests), sur une base MongoDB préparée par la
commande `migrer` et **dont les collections seront vidées**. Le plus simple :
lancer la base seule depuis le dépôt de la base (avec son propre `.env`, voir
son README), y préparer la base `videotheque_test`, puis lancer les tests avec
le compte d'administration (les tests vident aussi le journal, ce que le compte
de l'API ne peut pas faire) :

```bash
cd ../RT0705-videotheque-data-base && docker compose up -d --build
```

```bash
BASE=videotheque_test DONNEES_DEMO=0 docker compose run --rm migration
```

```bash
cd ../RT0705-videotheque-api && pip install -r requirements-dev.txt
```

```bash
DATABASE_URL_TEST="mongodb://videotheque:<MONGO_ROOT_PASSWORD>@localhost:27017/videotheque_test?authSource=admin" python -m pytest
```

## Organisation du dépôt

| Fichier | Contenu |
|---|---|
| `app/__init__.py` | création de l'application, configuration, en-têtes de sécurité |
| `app/auth.py` | comptes, jetons, verrouillage, contrôle des rôles |
| `app/validation.py` | contrôle des données reçues |
| `app/films.py`, `avis.py`, `genres.py`, `prets.py` | ressources du catalogue |
| `app/utilisateurs.py`, `journal.py`, `audit.py` | administration des comptes, journal d'audit |
| `app/echanges.py`, `statistiques.py` | import / export JSON, chiffres clés |
| `app/cli.py` | commandes `init-admin` et `mot-de-passe` |
| `app/db.py`, `erreurs.py` | connexion à MongoDB (pymongo), identifiants entiers, erreurs au format JSON |
| `docker-compose*.yml`, `deploiement/Caddyfile` | création coordonnée des conteneurs, proxy HTTPS |
| `Dockerfile`, `demarrage.sh`, `gunicorn.conf.py` | image Flask commune à l'API et au site (voir « Conteneurs ») |
| `scripts/` | génération de `.env`, sauvegarde, restauration, test de l'API, export de l'autorité HTTPS, création d'un fichier de vidéothèque depuis Wikidata |
| `tests/` | tests automatiques |

## Configuration

Variables du fichier `.env` (lues par `docker compose`) :

| Variable | Rôle |
|---|---|
| `MONGO_ROOT_PASSWORD` | mot de passe du compte d'administration de MongoDB (migrations, sauvegardes), fixé à la création du volume |
| `API_DB_PASSWORD` | mot de passe du compte MongoDB restreint utilisé par l'API |
| `API_SECRET_KEY`, `WEB_SECRET_KEY` | clés de signature des jetons et du cookie de session |
| `ADMIN_EMAIL`, `ADMIN_MOT_DE_PASSE` | premier administrateur, créé au démarrage s'il n'existe pas |
| `INSCRIPTION` | `validation` (défaut), `ouverte` ou `fermee` |
| `DONNEES_DEMO` | `1` : charge les données de démonstration à la création de la base, puis complète celles qui manquent à chaque démarrage |
| `WEB_PORT` | port du site en HTTP (8080) |
| `NOM_DU_SITE` | nom ou adresse IP du site en HTTPS |
| `COMPOSE_FILE` | `docker-compose.yml:docker-compose.https.yml` pour le mode HTTPS (variable de Docker Compose) |

Variables lues par l'API elle-même : `DATABASE_URL`
(`mongodb://compte:mot_de_passe@hote:27017/base`), `SECRET_KEY`, `INSCRIPTION`,
`DUREE_JETON_S` (14400), `MAX_ECHECS_CONNEXION` (5), `FENETRE_ECHECS_S` (900),
`DELAI_BASE_MS` (5000, durée maximale d'une opération sur la base).
