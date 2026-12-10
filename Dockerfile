# Image utilisateur Flask, commune aux deux serveurs de la vidéothèque :
# le conteneur « api » (API REST, ce dépôt) et le conteneur « web » (site,
# dépôt RT0705-videotheque-serveur) instancient tous deux cette image.
#
# Elle contient Python 3, Flask, gunicorn, les bibliothèques des deux
# serveurs et l'arborescence d'une application Flask (/srv/app, avec
# templates/ et static/). Le code n'y est pas copié : docker-compose.yml
# monte dans /srv/app le dossier app/ du dépôt concerné, un volume partagé
# avec l'hôte, en lecture seule.
#
# Construction : docker compose build. Le contexte supplémentaire
# « serveur » (le dépôt du site) fournit les dépendances du site, lues dans
# son requirements.txt : chaque dépôt garde ainsi la liste de ses dépendances.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=app

WORKDIR /srv
COPY requirements.txt requirements-api.txt
COPY --from=serveur requirements.txt requirements-site.txt
RUN pip install --no-cache-dir -r requirements-api.txt -r requirements-site.txt

# Compte sans privilège : les serveurs ne tournent jamais en root.
# Arborescence d'une application Flask, remplie par le volume partagé.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appli \
 && mkdir -p app/templates app/static

COPY demarrage.sh gunicorn.conf.py ./

USER appli
EXPOSE 5000

# Contrôle de santé : chaque serveur donne son chemin dans CHEMIN_SANTE.
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=5 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:5000' + os.environ.get('CHEMIN_SANTE', '/sante'), timeout=2)"]

# Serveur WSGI de production (le serveur de développement de Flask, avec son
# débogueur, n'est utilisé que par docker-compose.dev.yml).
ENTRYPOINT ["sh", "/srv/demarrage.sh"]
CMD ["gunicorn", "--config", "/srv/gunicorn.conf.py", "app:create_app()"]
