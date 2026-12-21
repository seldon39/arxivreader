"""Accès à arXiv : identifiants, métadonnées et version HTML des articles."""

import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import httpx

from .config import USER_AGENT
from .sanitize import arxiv_host

# 2607.17203, 2607.17203v2, 0704.0001 ; anciens identifiants : math.DG/0601001, hep-th/9901001v3
NEW_ID = r"\d{4}\.\d{4,5}"
OLD_ID = r"[a-z][a-z\-]*(?:\.[A-Z]{2})?/\d{7}"
ID_RE = re.compile(rf"(?<![\w.])({NEW_ID}|{OLD_ID})(v\d+)?(?![\w])")

# DOI DataCite d'un article arXiv (10.48550/arXiv.2401.12345) : lu comme « arXiv:2401.12345 »
DATACITE = re.compile(r"10\.48550/arxiv\.", re.I)

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


class ArxivError(Exception):
    pass


class ArxivUnavailable(ArxivError):
    """arXiv ne répond pas pour l'instant (429, 5xx, délai, connexion), même après quelques essais : rien de définitif,
    à redemander plus tard (jamais enregistré comme « pas de source » ou « pas de PDF »)."""


class ArxivRateLimited(ArxivUnavailable, httpx.HTTPError):
    """L'API d'arXiv refuse les requêtes (429 « Rate exceeded » sans délai donné : limite par adresse IP, partagée sur
    un réseau d'université) : abandon aussitôt, sans les essais de with_retry (chacun peut attendre 30 s avant d'être
    refusé). Aussi une erreur httpx, pour les appels qui n'attendent que celles-ci (repli, « non vérifié »…)."""

    def __init__(self, message="arXiv API refuses requests for now (rate exceeded)"):
        super().__init__(message)


def parse_arxiv_id(text):
    """Renvoie (identifiant sans version, version ou None) à partir d'un identifiant ou d'une URL."""
    text = DATACITE.sub("arXiv:", text.strip())
    text = re.sub(r"^arxiv:\s*", "", text, flags=re.I)
    match = ID_RE.search(text)
    if not match:
        raise ArxivError(f"Identifiant arXiv introuvable dans « {text} »")
    version = int(match.group(2)[1:]) if match.group(2) else None
    return strip_subject_class(match.group(1)), version


def strip_subject_class(arxiv_id):
    """math.DG/0211159 → math/0211159 : la forme des flux, de la recherche et de Semantic Scholar."""
    return re.sub(r"^([a-z][a-z\-]*)\.[A-Z]{2}/", r"\1/", arxiv_id)


# archives des anciens identifiants, disparues comprises (alg-geom, dg-ga…)
OLD_ARCHIVES = frozenset("""acc-phys adap-org alg-geom ao-sci astro-ph atom-ph bayes-an chao-dyn chem-ph cmp-lg comp-gas
cond-mat cs dg-ga funct-an gr-qc hep-ex hep-lat hep-ph hep-th math math-ph mtrl-th nlin nucl-ex nucl-th patt-sol physics
plasm-ph q-alg q-bio quant-ph solv-int supr-con""".split())


def _plausible(found):
    """Ancien identifiant : archive connue et mois de 01 à 12 (« questions/4567890 », pris dans une adresse web,
    ferait refuser par l'API tout le lot où il figure)."""
    archive, slash, number = found.partition("/")
    return not slash or (archive in OLD_ARCHIVES and "01" <= number[2:4] <= "12")


def extract_ids(text):
    """Tous les identifiants arXiv distincts d'un texte, dans l'ordre d'apparition."""
    seen = []
    for match in ID_RE.finditer(DATACITE.sub("arXiv:", text)):
        found = strip_subject_class(match.group(1))
        if found not in seen and _plausible(found):
            seen.append(found)
    return seen


def paper_key(arxiv_id):
    """Nom de dossier et clé de base de données pour un identifiant."""
    return arxiv_id.replace("/", "_")


@dataclass
class Metadata:
    arxiv_id: str
    version: int
    title: str
    authors: list
    abstract: str
    published: str
    updated: str
    categories: list
    primary_category: str
    doi: str = ""
    journal_ref: str = ""
    comment: str = ""
    links: dict = field(default_factory=dict)


def _client():
    return httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30)


def _arxiv_only(request):
    if not arxiv_host(str(request.url)):  # redirection vers un autre site : refusée avant d'être suivie
        raise ArxivError(f"image hors d'arXiv refusée : {request.url.host}")


def open_client():
    """Un seul client (connexion réutilisée) pour toutes les images d'un article ; chaque requête, redirections
    comprises, doit aller chez arXiv."""
    return httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30,
                        event_hooks={"request": [_arxiv_only]})


def with_retry(send, retry_on=(429, 503), delays=(3, 6, 9), sleep=None):
    """Requête répétée tant que le serveur répond « trop de requêtes » ou « indisponible ».
    Pas d'attente après la dernière tentative ; Retry-After respecté s'il donne des secondes (au plus 60).
    `sleep` : attente entre deux essais (une construction annulable l'interrompt)."""
    for delay in (*delays, None):
        response = send()
        if response.status_code not in retry_on or delay is None:
            return response
        wait = response.headers.get("Retry-After", "").strip()
        (sleep or time.sleep)(min(60, max(delay, int(wait) + 1)) if wait.isdigit() else delay)


API = "https://export.arxiv.org/api/query"
# arXiv demande au plus une requête toutes les 3 s, une à la fois : toutes les requêtes à l'API (fiches, recherche,
# auteurs suivis, texte collé…) prennent leur tour ici, dans api_get
API_PAUSE = 3
_api_lock = threading.Lock()
_api_last = 0.0
# après un refus de l'API, les appels suivants échouent sans requête pendant ce temps (s) : chaque nouvelle requête
# repousserait la fin de la limite
REFUSAL_PAUSE = 300
_refused_until = 0.0


def _refused(response):
    return response.status_code == 429 and not response.headers.get("Retry-After", "").strip().isdigit()


def api_get(client, params):
    """GET à l'API d'arXiv (fiches, recherche) : comme patient_get, mais un refus (« Rate exceeded », sans
    Retry-After) lève ArxivRateLimited aussitôt, et les appels des REFUSAL_PAUSE secondes suivantes aussi, sans
    requête. Un 429 avec Retry-After, un 503, un délai dépassé gardent les essais de patient_get."""
    def send(**extra):
        global _refused_until, _api_last
        if time.monotonic() < _refused_until:
            raise ArxivRateLimited()
        with _api_lock:  # un tour par essai : l'attente entre deux essais ne retient pas les autres requêtes
            if time.monotonic() < _refused_until:  # refus reçu pendant l'attente du tour
                raise ArxivRateLimited()
            delay = _api_last + API_PAUSE - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            try:
                response = client.get(API, params=params, **extra)
            finally:
                _api_last = time.monotonic()
            if _refused(response):
                _refused_until = time.monotonic() + REFUSAL_PAUSE
                raise ArxivRateLimited()
        return response
    try:
        return with_retry(send)
    except httpx.TimeoutException:
        time.sleep(3)
        return with_retry(lambda: send(timeout=120))


def patient_get(client, url, **kwargs):
    """GET avec un second essai, plus patient (2 min), si le premier dépasse le délai : l'API d'arXiv est parfois
    très lente (le lundi matin…) sans être en panne."""
    try:
        return with_retry(lambda: client.get(url, **kwargs))
    except httpx.TimeoutException:
        time.sleep(3)
        return with_retry(lambda: client.get(url, **kwargs, timeout=120))


def _text(node, path):
    found = node.find(path)
    return " ".join(found.text.split()) if found is not None and found.text else ""


def fetch_metadata(arxiv_id, fallback=True):
    # nouvelle tentative si arXiv répond 503 (ou 429 avec délai)
    # `fallback` : sans lui, un refus de l'API passe (./arxivreader check vérifie l'API elle-même)
    with _client() as client:
        try:
            response = api_get(client, {"id_list": arxiv_id})
        except ArxivRateLimited:
            if not fallback:
                raise
            return oai_metadata(arxiv_id)  # l'API refuse : la notice de l'OAI-PMH, qui a sa propre limite
    # identifiant mal formé (math/9999999) : l'API répond 400 avec une entrée « Error » (<id>…/api/errors#…</id>) ;
    # identifiant bien formé mais inexistant (2613.00001) : 200 sans entrée
    if response.status_code == 400 and "/api/errors" in response.text:
        raise ArxivError(f"Article {arxiv_id} introuvable sur arXiv")
    response.raise_for_status()
    entry = ET.fromstring(response.text).find(f"{ATOM}entry")
    if entry is None or not _text(entry, f"{ATOM}title") or "/api/errors" in _text(entry, f"{ATOM}id"):
        raise ArxivError(f"Article {arxiv_id} introuvable sur arXiv")
    return _metadata(arxiv_id, entry)


def _metadata(arxiv_id, entry):
    entry_id = _text(entry, f"{ATOM}id")
    version = re.search(r"v(\d+)$", entry_id)
    primary = entry.find(f"{ARXIV_NS}primary_category")
    return Metadata(
        arxiv_id=arxiv_id,
        version=int(version.group(1)) if version else 1,
        title=_text(entry, f"{ATOM}title"),
        authors=[_text(a, f"{ATOM}name") for a in entry.findall(f"{ATOM}author")],
        abstract=_text(entry, f"{ATOM}summary"),
        published=_text(entry, f"{ATOM}published"),
        updated=_text(entry, f"{ATOM}updated"),
        categories=[c.get("term") for c in entry.findall(f"{ATOM}category")],
        primary_category=primary.get("term") if primary is not None else "",
        doi=_text(entry, f"{ARXIV_NS}doi"),
        journal_ref=_text(entry, f"{ARXIV_NS}journal_ref"),
        comment=_text(entry, f"{ARXIV_NS}comment"),
    )


OAI = "https://oaipmh.arxiv.org/oai"
RAW = "{http://arxiv.org/OAI/arXivRaw/}"
OAI_TIMEOUT = httpx.Timeout(30, connect=10, read=20)


def oai_metadata(arxiv_id):
    """Fiche d'après l'OAI-PMH d'arXiv (notice arXivRaw), quand l'API refuse les requêtes. Elle décrit la dernière
    version : pour une version plus ancienne demandée (« …v2 »), son numéro et sa date, mais titre et résumé de la
    dernière. Échec de l'OAI-PMH : ArxivRateLimited (la cause première), pas une erreur de plus."""
    from email.utils import parsedate_to_datetime
    from .feed import _split_raw_authors  # feed importe ce module

    bare = strip_subject_class(re.sub(r"v\d+$", "", arxiv_id))
    wanted = re.search(r"v(\d+)$", arxiv_id)
    try:
        with _client() as client:
            response = client.get(OAI, params={"verb": "GetRecord", "identifier": f"oai:arXiv.org:{bare}",
                                               "metadataPrefix": "arXivRaw"}, timeout=OAI_TIMEOUT)
        response.raise_for_status()
        root = ET.fromstring(response.text)
    except (httpx.HTTPError, ET.ParseError) as error:
        raise ArxivRateLimited() from error
    if any(e.get("code") == "idDoesNotExist" for e in root.iter("{http://www.openarchives.org/OAI/2.0/}error")):
        raise ArxivError(f"Article {arxiv_id} introuvable sur arXiv")
    raw = root.find(f".//{RAW}arXivRaw")
    if raw is None or not _text(raw, f"{RAW}title"):
        raise ArxivRateLimited()
    dates = []
    for v in raw.findall(f"{RAW}version"):
        try:
            dates.append(parsedate_to_datetime(v.findtext(f"{RAW}date")).strftime("%Y-%m-%dT%H:%M:%SZ"))
        except (TypeError, ValueError):
            dates.append("")
    version = int(wanted.group(1)) if wanted else len(dates) or 1
    if dates and version > len(dates):
        raise ArxivError(f"Article {arxiv_id} introuvable sur arXiv")
    categories = _text(raw, f"{RAW}categories").split()
    return Metadata(
        arxiv_id=arxiv_id,
        version=version,
        title=_text(raw, f"{RAW}title"),
        authors=_split_raw_authors(raw.findtext(f"{RAW}authors")),
        abstract=_text(raw, f"{RAW}abstract"),
        published=dates[0] if dates else "",
        updated=dates[version - 1] if dates else "",
        categories=categories,
        primary_category=categories[0] if categories else "",
        doi=_text(raw, f"{RAW}doi"),
        journal_ref=_text(raw, f"{RAW}journal-ref"),
        comment=_text(raw, f"{RAW}comments"),
    )


def fetch_latest(arxiv_ids):
    """Fiche de la dernière version de chaque article, en une requête par centaine d'articles : {identifiant: Metadata}."""
    ids = list(dict.fromkeys(arxiv_ids))
    found = {}
    with _client() as client:
        for start in range(0, len(ids), 100):
            chunk = ids[start:start + 100]
            response = api_get(client, {"id_list": ",".join(chunk), "max_results": len(chunk)})
            response.raise_for_status()
            for entry in ET.fromstring(response.text).findall(f"{ATOM}entry"):
                key = re.search(r"abs/(.+?)(?:v\d+)?$", _text(entry, f"{ATOM}id"))
                if key and _text(entry, f"{ATOM}title"):
                    found[key.group(1)] = _metadata(key.group(1), entry)
    return found


def fetch_titles(arxiv_ids):
    """Titres et auteurs d'après arXiv, en une requête par centaine d'articles : {identifiant: (titre, auteurs)}."""
    ids = list(dict.fromkeys(arxiv_ids))
    found = {}
    with _client() as client:
        for start in range(0, len(ids), 100):
            chunk = ids[start:start + 100]
            response = api_get(client, {"id_list": ",".join(chunk), "max_results": len(chunk)})
            response.raise_for_status()
            for entry in ET.fromstring(response.text).findall(f"{ATOM}entry"):
                key = re.search(r"abs/(.+?)(?:v\d+)?$", _text(entry, f"{ATOM}id"))
                title = _text(entry, f"{ATOM}title")
                if key and title:
                    found[key.group(1)] = (title, [_text(a, f"{ATOM}name") for a in entry.findall(f"{ATOM}author")])
    return found


def fetch_html(arxiv_id, version, ar5iv=True):
    """Version HTML (LaTeXML) de l'article : arxiv.org/html, sinon ar5iv (qui sert une autre version que celle demandée :
    `ar5iv` faux pour une version archivée).

    Renvoie (html, url de base pour les images, nom de la source) ou None.
    """
    candidates = [(f"https://arxiv.org/html/{arxiv_id}v{version}", "arxiv-html")]
    if ar5iv:
        candidates.append((f"https://ar5iv.labs.arxiv.org/html/{arxiv_id}", "ar5iv"))
    with _client() as client:
        for url, source in candidates:
            response = patient_get(client, url)
            if response.status_code == 200 and "ltx_document" in response.text:
                base = str(response.url)
                return response.text, base if base.endswith("/") else base + "/", source
    return None


MAX_SOURCE_BYTES = 60_000_000


TRANSIENT = (429, 500, 502, 503, 504)


def _download(url, delays=(3, 6, 9), sleep=None):
    """Fichier d'arXiv (au plus MAX_SOURCE_BYTES), ou None si arXiv dit qu'il n'existe pas (404…) ou s'il est trop
    gros. Indisponible (TRANSIENT, délai, connexion) : nouveaux essais (Retry-After respecté), puis ArxivUnavailable."""
    for delay in (*delays, None):
        try:
            with _client() as client, client.stream("GET", url) as response:
                if response.status_code not in TRANSIENT:
                    if response.status_code != 200:
                        return None
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > MAX_SOURCE_BYTES:
                            return None
                        chunks.append(chunk)
                    return b"".join(chunks)
                problem, wait = f"HTTP {response.status_code}", response.headers.get("Retry-After", "").strip()
        except httpx.TransportError as error:  # délai dépassé, connexion refusée ou coupée
            problem, wait = f"{type(error).__name__}: {error}", ""
        if delay is None:
            raise ArxivUnavailable(f"{url}: {problem}")
        (sleep or time.sleep)(min(60, max(delay, int(wait) + 1)) if wait.isdigit() else delay)


def fetch_source(arxiv_id, version):
    """Source déposée sur arXiv (archive tar.gz ou .tex compressé), ou None (pas de source, trop grosse) ; version
    None : la dernière (demandée avant de connaître la version, pendant la lecture de la fiche). ArxivUnavailable :
    à redemander."""
    return _download(f"https://arxiv.org/e-print/{arxiv_id}" + (f"v{version}" if version else ""))


def fetch_pdf(arxiv_id, version, patient=True):
    """PDF de l'article (articles sans version HTML : lus dans le PDF), ou None. ArxivUnavailable : à redemander.
    `patient` : nouveaux essais (import, en arrière-plan) ; sinon un seul (une requête de la page n'attend pas)."""
    data = _download(f"https://arxiv.org/pdf/{arxiv_id}v{version}", **({} if patient else {"delays": ()}))
    return data if data and data[:5] == b"%PDF-" else None


MAX_ASSET_BYTES = 20_000_000


def fetch_asset(url, client):
    """Image de l'article (au plus 20 Mo), avec le client de l'import en cours."""
    with client.stream("GET", url) as response:
        response.raise_for_status()
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > MAX_ASSET_BYTES:
                raise ArxivError(f"image trop grosse : {url}")
            chunks.append(chunk)
        return b"".join(chunks), response.headers.get("content-type", "")
