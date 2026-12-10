"""Création du fichier de vidéothèque depuis Wikidata (scripts/videotheque_wikidata.py).

Les réponses de Wikidata sont simulées, à partir de réponses réelles abrégées :
ces tests ne demandent pas de réseau. Le dernier vérifie, sur la base de test,
que le fichier produit est accepté tel quel par l'import de l'API.
"""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

CHEMIN = Path(__file__).parents[1] / "scripts" / "videotheque_wikidata.py"
_spec = importlib.util.spec_from_file_location("videotheque_wikidata", CHEMIN)
wikidata = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(wikidata)


def objet(identifiant):
    return {"mainsnak": {"datavalue": {"value": {"id": identifiant}}}, "rank": "normal"}


def valeur(contenu):
    return {"mainsnak": {"datavalue": {"value": contenu}}, "rank": "normal"}


# Recherche « Alien » : un jeu vidéo et une espèce de fiction précèdent le film.
RECHERCHE = {"search": [{"id": "Q3611748", "label": "Alien", "description": "jeu vidéo de 1984"},
                        {"id": "Q209758", "label": "Alien", "description": "espèce de créatures extraterrestres de fiction"},
                        {"id": "Q103569", "label": "Alien", "description": "film de Ridley Scott, sorti en 1979"}]}
FICHES = {
    "Q3611748": {"id": "Q3611748", "labels": {"fr": {"value": "Alien"}},
                 "claims": {"P31": [objet("Q7889")]}},
    "Q209758": {"id": "Q209758", "labels": {"fr": {"value": "Alien"}},
                "claims": {"P31": [objet("Q15632617")]}},
    "Q103569": {
        "id": "Q103569",
        "labels": {"mul": {"value": "Alien"}},
        "descriptions": {"fr": {"value": "film de Ridley Scott, sorti en 1979"}},
        "sitelinks": {"frwiki": {"title": "Alien (film)", "url": "https://fr.wikipedia.org/wiki/Alien_(film)"}},
        "claims": {
            "P31": [objet("Q11424")],
            "P1476": [valeur({"text": "Alien", "language": "en"})],
            "P577": [valeur({"time": "+1979-05-25T00:00:00Z", "precision": 11}),
                     valeur({"time": "+1979-10-25T00:00:00Z", "precision": 11})],
            "P57": [objet("Q56005")],
            "P2047": [valeur({"amount": "+117", "unit": "http://www.wikidata.org/entity/Q7727"})],
            "P136": [objet("Q200092"), objet("Q471839"), objet("Q2484376"), objet("Q1342372")],
            "P1651": [valeur("is2EMy3u0xc")],
        },
    },
}
LIBELLES = {"Q56005": "Ridley Scott", "Q200092": "film d'horreur", "Q471839": "film de science-fiction",
            "Q2484376": "thriller", "Q1342372": "film catastrophe"}


def faux_wikidata(parametres):
    """Répond comme l'API de Wikidata aux trois appels du script."""
    if parametres["action"] == "wbsearchentities":
        return RECHERCHE if parametres["search"] == "Alien" else {"search": []}
    ids = parametres["ids"].split("|")
    if parametres["props"] == "labels":
        return {"entities": {i: {"id": i, "labels": {"fr": {"value": LIBELLES[i]}}} for i in ids}}
    return {"entities": {i: FICHES[i] for i in ids}}


@pytest.fixture
def hors_ligne(monkeypatch):
    monkeypatch.setattr(wikidata, "appeler", faux_wikidata)


def test_cree_le_fichier_au_format_d_echange(hors_ligne):
    videotheque = wikidata.creer_videotheque(["Alien"], "physique", "Blu-ray")
    assert (videotheque["format"], videotheque["version"]) == ("videotheque-rt0705", 1)
    assert videotheque["films"] == [{
        "titre": "Alien", "titre_original": None, "annee": 1979, "realisateur": "Ridley Scott",
        "duree_min": 117, "synopsis": "Film de Ridley Scott, sorti en 1979.",
        "support": "physique", "format": "Blu-ray", "emplacement": None, "affiche_url": None,
        "bande_annonce_url": "https://www.youtube.com/watch?v=is2EMy3u0xc",
        "wikipedia_url": "https://fr.wikipedia.org/wiki/Alien_(film)",
        # « film catastrophe » n'a pas d'équivalent : il est ignoré
        "genres": ["Horreur", "Science-fiction", "Thriller"],
    }]
    json.dumps(videotheque)     # sérialisable tel quel


def test_l_annee_departage_et_les_titres_introuvables_sont_signales(hors_ligne, capsys):
    assert len(wikidata.creer_videotheque(["Alien (1979)"])["films"]) == 1
    assert wikidata.creer_videotheque(["Alien (1986)", "Film inexistant"])["films"] == []
    erreurs = capsys.readouterr().err
    assert "Introuvable sur Wikidata : Alien (1986)" in erreurs
    assert "Introuvable sur Wikidata : Film inexistant" in erreurs


def test_genres_ramenes_a_ceux_de_la_videotheque():
    assert wikidata.genres_de(["comédie musicale", "film musical"]) == ["Comédie musicale"]
    assert wikidata.genres_de(["comédie dramatique"]) == ["Comédie", "Drame"]
    assert wikidata.genres_de(["film noir", "western spaghetti"]) == ["Policier", "Western"]
    assert wikidata.genres_de(["film catastrophe"]) == []


def test_un_film_d_animation_est_classe_en_animation(hors_ligne, monkeypatch):
    fiche = {**FICHES["Q103569"], "claims": {**FICHES["Q103569"]["claims"], "P31": [objet("Q202866")],
                                             "P136": [objet("Q200092")]}}
    monkeypatch.setitem(FICHES, "Q103569", fiche)
    assert wikidata.creer_videotheque(["Alien"])["films"][0]["genres"] == ["Animation", "Horreur"]


def test_nouvel_essai_apres_un_refus_temporaire(monkeypatch):
    reponses = [urllib.error.HTTPError(wikidata.API, 429, "Too Many Requests", {"Retry-After": "2"}, None),
                io.BytesIO(json.dumps({"search": []}).encode())]

    def ouvrir(requete, timeout):
        assert timeout == wikidata.DELAI_S and requete.get_header("User-agent") == wikidata.AGENT
        reponse = reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    attentes = []
    monkeypatch.setattr(wikidata.urllib.request, "urlopen", ouvrir)
    assert wikidata.appeler({"action": "wbsearchentities"}, attendre=attentes.append) == {"search": []}
    assert attentes == [2]

    # refus répétés : abandon après le dernier essai
    def toujours_refuser(requete, timeout):
        raise urllib.error.HTTPError(wikidata.API, 503, "Service Unavailable", {}, None)

    monkeypatch.setattr(wikidata.urllib.request, "urlopen", toujours_refuser)
    with pytest.raises(wikidata.ErreurWikidata):
        wikidata.appeler({"action": "wbsearchentities"}, attendre=attentes.append)
    assert len(attentes) == 1 + wikidata.ESSAIS - 1


def test_fichier_accepte_par_l_import_de_l_api(hors_ligne, client, comptes):
    videotheque = wikidata.creer_videotheque(["Alien"], "numerique", "MKV")
    admin = comptes("Admin", role="admin")
    reponse = client.post("/api/v1/import", json=videotheque, headers=admin)
    assert reponse.status_code == 200, reponse.json
    assert reponse.json == {"importes": 1, "ignores": []}
    film = client.get("/api/v1/films", query_string={"q": "alien"}).json["films"][0]
    assert (film["titre"], film["annee"], film["support"], film["genres"]) == (
        "Alien", 1979, "numerique", ["Horreur", "Science-fiction", "Thriller"])
