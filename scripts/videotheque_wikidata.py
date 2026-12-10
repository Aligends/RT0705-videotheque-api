#!/usr/bin/env python3
"""Crée un fichier de vidéothèque à partir de Wikidata (appels externes).

Le sujet permet de créer le fichier de la vidéothèque « manuellement, ou à
l'aide d'une fonction exploitant des appels externes ». Ce script interroge
l'API publique de Wikidata (https://www.wikidata.org/w/api.php), un service
REST qui répond en JSON, et écrit les films trouvés au format d'échange de
l'application (le format de GET /export), prêt à être importé :

    python3 scripts/videotheque_wikidata.py "Alien (1979)" "Le Voyage de Chihiro" -o videotheque.json

puis, au choix, la page « Importer » du site (administrateur) ou :

    curl -X POST http://127.0.0.1:5001/api/v1/import -H "Authorization: Bearer <jeton>" \\
         -H "Content-Type: application/json" --data-binary @videotheque.json

Pour chaque titre : recherche (wbsearchentities), lecture des fiches
(wbgetentities), choix de la première qui est un film, puis lecture des noms
du réalisateur et des genres. Une année entre parenthèses départage les
homonymes : « Alien (1979) ». Le script ne dépend que de la bibliothèque
standard de Python.

Côté client, il applique la gestion des fautes vue en cours : délai d'attente
sur chaque appel, nouvel essai après un refus temporaire (429, 503, base
surchargée) en respectant le délai demandé par le serveur, abandon après
quatre essais.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API = "https://www.wikidata.org/w/api.php"
AGENT = "RT0705-videotheque/1.0 (projet etudiant ; https://www.mediawiki.org/wiki/API:Etiquette)"
DELAI_S = 15
ESSAIS = 4
LANGUES = "fr|mul|en"           # « mul » : libellé commun à toutes les langues
FORMAT = "videotheque-rt0705"

# Natures Wikidata (P31) reconnues comme des films.
TYPES_FILM = {"Q11424", "Q202866", "Q24869", "Q506240", "Q24862", "Q226730", "Q20650540"}
FILM_D_ANIMATION = "Q202866"
MINUTE, SECONDE, HEURE = "Q7727", "Q11574", "Q25235"
# Libellés de genres Wikidata (en français) ramenés aux genres de la vidéothèque.
GENRES = (
    (("science-fiction",), "Science-fiction"),
    (("horreur", "épouvante"), "Horreur"),
    (("comédie musicale", "film musical"), "Comédie musicale"),
    (("comédie", "comique", "humour"), "Comédie"),
    (("animation",), "Animation"),
    (("aventure",), "Aventure"),
    (("action",), "Action"),
    (("fantastique", "fantasy", "merveilleux"), "Fantastique"),
    (("thriller", "suspense"), "Thriller"),
    (("policier", "criminel", "crime", "gangsters", "film noir"), "Policier"),
    (("romantique", "romance"), "Romance"),
    (("guerre",), "Guerre"),
    (("western",), "Western"),
    (("dramatique", "drame"), "Drame"),
    (("documentaire",), "Documentaire"),
)
MAX_GENRES = 10
YOUTUBE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class ErreurWikidata(Exception):
    """Wikidata injoignable ou réponse inexploitable."""


def appeler(parametres, attendre=time.sleep):
    """Appel GET à l'API de Wikidata ; renvoie la réponse JSON décodée.

    Délai d'attente de DELAI_S secondes ; après un refus temporaire, attend
    le délai indiqué (en-tête Retry-After) puis réessaie, ESSAIS fois au plus.
    """
    adresse = API + "?" + urllib.parse.urlencode({**parametres, "format": "json", "maxlag": 5})
    requete = urllib.request.Request(adresse, headers={"User-Agent": AGENT,
                                                       "Accept": "application/json"})
    for essai in range(1, ESSAIS + 1):
        try:
            with urllib.request.urlopen(requete, timeout=DELAI_S) as reponse:
                donnees = json.load(reponse)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or essai == ESSAIS:
                raise ErreurWikidata(f"Wikidata a répondu {e.code}.") from None
            delai = e.headers.get("Retry-After", "")
            attente = int(delai) if delai.isdigit() else 5 * essai
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            if essai == ESSAIS:
                raise ErreurWikidata(f"Wikidata injoignable : {e}") from None
            attente = 5 * essai
        else:
            erreur = donnees.get("error") if isinstance(donnees, dict) else None
            if not erreur:
                return donnees
            if erreur.get("code") != "maxlag" or essai == ESSAIS:
                raise ErreurWikidata(f"Wikidata : {erreur.get('info', erreur.get('code'))}")
            attente = 5 * essai
        print(f"  Wikidata occupé, nouvel essai dans {attente} s…", file=sys.stderr)
        attendre(min(attente, 60))
    raise ErreurWikidata("Wikidata injoignable.")   # pas atteint


def valeurs(entite, propriete):
    """Valeurs (datavalue.value) d'une propriété d'une fiche Wikidata."""
    return [declaration["mainsnak"]["datavalue"]["value"]
            for declaration in entite.get("claims", {}).get(propriete, [])
            if declaration.get("mainsnak", {}).get("datavalue")
            and declaration.get("rank") != "deprecated"]


def libelle(entite):
    """Nom en français, à défaut le nom commun à toutes les langues, puis l'anglais."""
    noms = entite.get("labels", {})
    for langue in ("fr", "mul", "en"):
        if langue in noms:
            return noms[langue]["value"]
    return None


def lire_fiches(identifiants, proprietes):
    """Fiches Wikidata par paquets de 50 (limite de l'API), dans l'ordre demandé."""
    fiches = {}
    for debut in range(0, len(identifiants), 50):
        reponse = appeler({"action": "wbgetentities", "ids": "|".join(identifiants[debut:debut + 50]),
                           "props": proprietes, "languages": LANGUES, "sitefilter": "frwiki"})
        fiches.update(reponse.get("entities", {}))
    return [fiches[i] for i in identifiants if i in fiches and "missing" not in fiches[i]]


def annee_de(entite):
    """Année de la première sortie (P577), si elle est connue au moins à l'année près."""
    annees = []
    for date in valeurs(entite, "P577"):
        if date.get("precision", 0) >= 9 and (trouve := re.match(r"^\+(\d{4})-", date.get("time", ""))):
            annees.append(int(trouve.group(1)))
    annee = min(annees, default=None)
    return annee if annee and 1888 <= annee <= 2100 else None


def duree_de(entite):
    """Durée en minutes (P2047), convertie si elle est donnée en secondes ou en heures."""
    for quantite in valeurs(entite, "P2047"):
        unite = quantite.get("unit", "").rsplit("/", 1)[-1]
        try:
            valeur = float(quantite["amount"])
        except (KeyError, ValueError):
            continue
        minutes = {MINUTE: valeur, SECONDE: valeur / 60, HEURE: valeur * 60}.get(unite)
        if minutes and minutes >= 1:
            return round(minutes)
    return None


def genres_de(libelles_genres):
    """Genres de la vidéothèque correspondant aux libellés Wikidata (les autres sont ignorés)."""
    genres = []
    for nom in libelles_genres:
        nom = nom.lower()
        for mots, genre in GENRES:
            if any(mot in nom for mot in mots):
                if genre not in genres:
                    genres.append(genre)
                if genre == "Comédie musicale":
                    break       # « comédie musicale » n'est pas aussi une comédie
    return sorted(genres)[:MAX_GENRES]


def chercher(titre):
    """Fiche Wikidata du film qui porte ce titre ; une année entre parenthèses départage."""
    annee = None
    if trouve := re.match(r"^(.*\S)\s*\((\d{4})\)$", titre.strip()):
        titre, annee = trouve.group(1), int(trouve.group(2))
    resultats = appeler({"action": "wbsearchentities", "search": titre, "language": "fr",
                         "uselang": "fr", "type": "item", "limit": 10}).get("search", [])
    identifiants = [r["id"] for r in resultats]
    if not identifiants:
        return None
    for fiche in lire_fiches(identifiants, "labels|descriptions|claims|sitelinks/urls"):
        natures = {v.get("id") for v in valeurs(fiche, "P31")}
        if natures & TYPES_FILM and (annee is None or annee_de(fiche) == annee):
            return fiche
    return None


def film_de(fiche, noms, support, format_):
    """Film au format d'échange de la vidéothèque, à partir de sa fiche Wikidata."""
    titre = libelle(fiche)
    originaux = [v["text"] for v in valeurs(fiche, "P1476") if v.get("text")]
    titre_original = originaux[0][:255] if originaux and originaux[0].lower() != titre.lower() else None
    realisateurs = [noms[v["id"]] for v in valeurs(fiche, "P57") if v.get("id") in noms]
    description = (fiche.get("descriptions", {}).get("fr") or {}).get("value")
    synopsis = None
    if description:
        synopsis = description[0].upper() + description[1:]
        synopsis += "" if synopsis.endswith((".", "!", "?")) else "."
    lien = (fiche.get("sitelinks", {}).get("frwiki") or {}).get("url")
    videos = [v for v in valeurs(fiche, "P1651") if isinstance(v, str) and YOUTUBE.match(v)]
    affiches = [v for v in valeurs(fiche, "P3383") if isinstance(v, str)]
    natures = {v.get("id") for v in valeurs(fiche, "P31")}
    return {
        "titre": titre[:255],
        "titre_original": titre_original,
        "annee": annee_de(fiche),
        "realisateur": ", ".join(realisateurs)[:255] or None,
        "duree_min": duree_de(fiche),
        "synopsis": synopsis,
        "support": support,
        "format": format_,
        "emplacement": None,
        "affiche_url": ("https://commons.wikimedia.org/wiki/Special:FilePath/"
                        + urllib.parse.quote(affiches[0].replace(" ", "_")) + "?width=400")
                       if affiches else None,
        "bande_annonce_url": f"https://www.youtube.com/watch?v={videos[0]}" if videos else None,
        "wikipedia_url": lien if lien and lien.startswith("https://fr.wikipedia.org/") else None,
        "genres": genres_de([*(noms[v["id"]] for v in valeurs(fiche, "P136") if v.get("id") in noms),
                             *(["animation"] if FILM_D_ANIMATION in natures else [])]),
    }


def creer_videotheque(titres, support="physique", format_=None):
    """Fichier de vidéothèque (dictionnaire) pour la liste de titres ; signale les titres introuvables."""
    fiches = []
    for titre in titres:
        fiche = chercher(titre)
        if fiche is None or not libelle(fiche):
            print(f"Introuvable sur Wikidata : {titre}", file=sys.stderr)
        else:
            print(f"Trouvé : {titre} -> {fiche['id']}", file=sys.stderr)
            fiches.append(fiche)
    references = sorted({v["id"] for fiche in fiches for p in ("P57", "P136")
                         for v in valeurs(fiche, p) if v.get("id")})
    noms = {fiche["id"]: libelle(fiche) for fiche in lire_fiches(references, "labels") if libelle(fiche)}
    return {"format": FORMAT, "version": 1,
            "exporte_le": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "films": [film_de(fiche, noms, support, format_) for fiche in fiches]}


def main(arguments=None):
    lecteur = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    lecteur.add_argument("titres", nargs="*", help="titres des films ; « Titre (année) » départage")
    lecteur.add_argument("--liste", help="fichier texte : un titre par ligne (# pour un commentaire)")
    lecteur.add_argument("--support", choices=("physique", "numerique"), default="physique")
    lecteur.add_argument("--format", dest="format_", help="DVD, Blu-ray, MKV…")
    lecteur.add_argument("-o", "--sortie", help="fichier JSON à écrire (sinon : sortie standard)")
    options = lecteur.parse_args(arguments)
    titres = list(options.titres)
    if options.liste:
        with open(options.liste, encoding="utf-8") as fichier:
            titres += [ligne.strip() for ligne in fichier if ligne.strip() and not ligne.startswith("#")]
    if not titres:
        lecteur.error("aucun titre donné")
    try:
        videotheque = creer_videotheque(titres, options.support, options.format_)
    except ErreurWikidata as e:
        print(e, file=sys.stderr)
        return 1
    texte = json.dumps(videotheque, ensure_ascii=False, indent=2) + "\n"
    if options.sortie:
        with open(options.sortie, "w", encoding="utf-8") as fichier:
            fichier.write(texte)
        print(f"{len(videotheque['films'])} film(s) écrit(s) dans {options.sortie}", file=sys.stderr)
    else:
        sys.stdout.write(texte)
    return 0 if videotheque["films"] else 1


if __name__ == "__main__":
    sys.exit(main())
