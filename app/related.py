"""Papiers liés à un article (à la manière de Connected Papers), d'après Semantic Scholar.

Candidats : les références de l'article, les articles qui le citent, et les articles souvent cités par ces
voisins directs (second niveau). Proximité de chacun avec lui : références communes (couplage bibliographique)
et articles qui les citent ensemble (co-citation), rapportées à la taille des listes, plus un peu pour le lien
direct. Les plus proches (40 ; 100 avec une clé d'API de Semantic Scholar : le choix se fait parmi les candidats déjà
téléchargés, sans requête de plus) forment le graphe ; deux d'entre eux sont reliés selon leurs références communes
(ou si l'un cite l'autre). À côté : les travaux antérieurs (les plus cités par le graphe) et dérivés (ceux qui
citent le plus d'articles du graphe). Le graphe est gardé quinze jours.

Requêtes : ses références, ses citations, les références des candidats par lots de 500, puis les fiches du
second niveau (l'article lui-même est décrit d'après arXiv : une requête de moins à Semantic Scholar, dont le
quota sans clé est partagé).

La page ne l'attend pas dans une seule requête : start() lance la construction en arrière-plan, status() dit où
elle en est (étape, lot), cancel() l'arrête (aussitôt pour la page ; pour le serveur, au prochain point de contrôle,
entre deux requêtes ou pendant une attente — rien n'est gardé).
"""

import difflib
import itertools
from collections import Counter, defaultdict
import json
import re
import threading
import time
import unicodedata

import httpx

from . import aithemes, db, s2, themes
from .arxiv import fetch_metadata, fetch_titles, with_retry
from .feed import tex_text

S2 = s2.GRAPH
FIELDS = "paperId,title,year,citationCount,externalIds,authors"
NODES = 40          # articles du graphe sans clé d'API
NODES_KEYED = 100   # avec une clé : la limite ne choisit que parmi les candidats déjà téléchargés (aucune requête en plus)
SECOND = 300        # voisins de second niveau examinés (une requête de plus)
EDGES = 4           # liens gardés par article (les plus forts)
SIDE = 15           # travaux antérieurs et dérivés (SIDE_KEYED pour un graphe de NODES_KEYED articles)
SIDE_KEYED = 25
DIRECT = 0.05       # proximité ajoutée pour un lien direct (référence de l'article, ou article qui le cite)
COCITED = 0.35      # co-citations rapportées à (citations · citations de l'article) ** COCITED
CANDIDATES = 1200     # au-delà (article très cité), seules les 1000 citations rendues par S2 et les références comptent
KEEP_DAYS = 15
FORMAT = 4           # forme des graphes gardés (2 : second niveau, travaux antérieurs et dérivés ; 3 : tous les liens ; 4 : titres d'arXiv)
SCHEMA = """CREATE TABLE IF NOT EXISTS related_graphs (
    arxiv_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    built_at TEXT DEFAULT (datetime('now'))
)"""
_lock = threading.Lock()  # un graphe construit à la fois (Semantic Scholar limite les requêtes)


class RelatedError(Exception):
    pass


class Cancelled(Exception):
    """Construction annulée depuis la page."""


class Job:
    """Construction d'un graphe en arrière-plan : état et étape lus par la page, annulation."""

    def __init__(self, arxiv_id):
        self.arxiv_id = arxiv_id
        self.state = "building"  # building, done, error, cancelled
        self.step, self.done, self.total = "start", 0, 0  # « waiting » seulement derrière une autre construction
        self.result = None
        self.error = None
        self.cancel = threading.Event()
        self.ended = None  # fin (time.monotonic) : la construction est oubliée un peu après

    def view(self):
        return {"id": self.arxiv_id, "state": self.state, "step": self.step, "done": self.done, "total": self.total,
                "code": self.error, "graph": self.result if self.state == "done" else None}


_jobs = {}                      # identifiant arXiv → dernière construction
MAX_BUILDING = 3                # constructions en cours au plus (une à la fois avance, les autres attendent)
FORGET = 600                    # secondes après lesquelles une construction finie est oubliée (son graphe est gardé en base)
_jobs_lock = threading.Lock()
_current = threading.local()    # construction menée par ce fil (aucune : appel direct, tests)


def _step(name, done=0, total=0):
    """Étape de la construction en cours, vue par la page ; point de contrôle de l'annulation."""
    job = getattr(_current, "job", None)
    if job is None:
        return
    if job.cancel.is_set():
        raise Cancelled()
    job.step, job.done, job.total = name, done, total


def _wait(seconds):
    """Attente entre deux requêtes (quota de Semantic Scholar) ; une annulation l'interrompt aussitôt."""
    job = getattr(_current, "job", None)
    if job is None:
        time.sleep(seconds)
    elif job.cancel.wait(seconds):
        raise Cancelled()


def _ensure():
    with db.connect() as connection:
        connection.execute(SCHEMA)


RETRIES = (3, 6, 12, 20)  # sans clé, le quota de Semantic Scholar est partagé : on patiente plus longtemps
UNKEYED_PAUSE = 1.2  # sans clé : une requête toutes les 1,2 s, comme toujours (avec une clé : s2.pace)


def _answer(response, keyed=False):
    """Réponse JSON de Semantic Scholar, ou une erreur dont la page dit la cause. `keyed` : requête faite avec une clé."""
    if response.status_code in (401, 403):  # clé expirée ou mal saisie ; sans clé : refus passager
        raise RelatedError("bad-key" if keyed else "unavailable")
    if response.status_code == 404:
        raise RelatedError("not-found")
    if response.status_code == 429:
        raise RelatedError("rate-limited")
    if response.status_code in (500, 502, 503, 504):
        raise RelatedError("unavailable")
    response.raise_for_status()
    try:
        return response.json()
    except ValueError:  # page HTML (proxy, panne) au lieu du JSON attendu
        raise RelatedError("bad-response")


def _get(client, url, api_key=None, **params):
    data = _answer(with_retry(s2.paced(lambda: client.get(url, params=params), api_key, _wait), retry_on=(429, 503, 504), delays=RETRIES, sleep=_wait), bool(api_key))
    if not isinstance(data, dict):
        raise RelatedError("bad-response")
    return data


def _paper(raw):
    """Article réduit à ce qu'affiche la page."""
    ids = raw.get("externalIds") if isinstance(raw.get("externalIds"), dict) else {}
    people = [(str(a.get("name") or "").strip(), a.get("authorId")) for a in raw.get("authors") or [] if isinstance(a, dict)]
    people = [(name, str(aid) if aid else None) for name, aid in people if name][:12]
    return {"id": raw["paperId"], "arxivId": ids.get("ArXiv") or None, "doi": ids.get("DOI") or None,
            "title": " ".join(str(raw.get("title") or "").split()), "year": raw.get("year"),
            "citations": raw.get("citationCount") or 0, "authors": [n for n, _ in people], "authorIds": [i for _, i in people]}


def _latin(name):
    """Nom écrit en alphabet latin (accents compris) : « Соболев », « 孙 » ne le sont pas."""
    letters = [c for c in name if c.isalpha()]
    return bool(letters) and all(unicodedata.name(c, "").startswith("LATIN") for c in letters)


def _unify_authors(papers):
    """Noms d'un même auteur (identifiant d'auteur Semantic Scholar) ramenés à une seule forme, latine quand l'une de
    ses fiches en a une (« Александр Владимирович Соболев » → « A. V. Sobolev ») : la forme latine la plus complète
    parmi celles du nom de famille le plus fréquent. Un auteur sans forme latine garde ses noms."""
    papers = list(papers)
    names = defaultdict(Counter)
    for paper in papers:
        for name, aid in zip(paper.get("authors") or [], paper.get("authorIds") or []):
            if aid:
                names[aid][name] += 1
    canon = {}
    for aid, forms in names.items():
        latin = [n for n in forms if _latin(n)]
        if not latin or len(forms) < 2:
            continue
        surnames = Counter()
        for n in latin:
            surnames[_norm(n.split()[-1])] += forms[n]
        top = surnames.most_common(1)[0][0]
        canon[aid] = max((n for n in latin if _norm(n.split()[-1]) == top), key=lambda n: (len(n.replace(".", "")), forms[n], n))
    for paper in papers:
        ids = paper.get("authorIds") or []
        paper["authors"] = [canon.get(aid, name) if aid else name for name, aid in zip(paper["authors"], ids)] + paper["authors"][len(ids):]


def _norm(title):
    """Titre réduit à ses lettres et chiffres, sans les commandes TeX (le titre d'arXiv d'un article se compare
    ainsi à celui de Semantic Scholar)."""
    title = re.sub(r"\\[a-zA-Z]+", "", title).replace("$", "")
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower())


# numéros : nombres, chiffres romains (en capitales, ou de toute casse après « part » ou en fin de titre) ;
# « N ! 1 » est un « N → ∞ » mal lu par Semantic Scholar, pas un numéro
NUMBERS = re.compile(r"\b\d+\b|\b[IVX]+\b|(?i:(?<=\bpart )[ivx]+\b|\b[ivx]+\s*$)")
GARBLED = re.compile(r"(?:!|→)\s*1\b")
PART = re.compile(r"\b(?:[IVX]+|[Pp]art|[Pp]artie|[Tt]eil)\b")
# complément qui annonce un autre texte que l'article (« X: erratum », « X: the singular case »)
OTHER_TEXT = re.compile(r"(?i)\b(?:errat\w*|addend\w*|corrigend\w*|correction|reply|comment\w*|appendix|supplement\w*|case|cases)\b")


def _numbers(title):
    return [n.lower() for n in NUMBERS.findall(GARBLED.sub("→∞", title))]


def _ids_for(paper, names):
    """Identifiants d'auteurs de Semantic Scholar pour les noms d'arXiv : gardés là où arXiv donne, au même rang, le
    même nom de famille, en alphabet latin (autre ordre, autres personnes, autre alphabet : plus d'appariement sûr)."""
    old, ids = paper.get("authors") or [], paper.get("authorIds") or []
    return [ids[i] if i < min(len(old), len(ids)) and _family(name) and _family(old[i]) == _family(name) else None
            for i, name in enumerate(names)]


def _family(name):
    """Nom de famille réduit (dernier mot, lettres et chiffres) ; "" pour un nom vide ou hors alphabet latin."""
    return _norm(name.split()[-1]) if name.split() else ""


def _surnames(paper):
    return {_norm(name.split()[-1]) for name in paper.get("authors") or [] if name.split()}


def _completed(a, b):
    """Un titre et le même suivi d'un complément (« The spectral theory of Toeplitz operators. (AM-99), Volume 99 ») :
    même article si les auteurs se recoupent et si le complément n'annonce pas une autre partie (« : part II ») ou
    un autre texte (« : erratum »)."""
    x, y = sorted((" ".join(a["title"].split()), " ".join(b["title"].split())), key=len)
    x = x.rstrip(" .")
    if len(x.split()) < 4 or not y.lower().startswith(x.lower()):
        return False
    rest = y[len(x):]
    if not re.match(r"\s*[.(:;,–—-]", rest) or PART.search(rest) or OTHER_TEXT.search(rest):
        return False
    return bool(_surnames(a) & _surnames(b))


def _ghost(paper):
    """Fiche sans identifiant arXiv ni DOI : c'est parmi elles que Semantic Scholar laisse des doublons (titre d'une
    première version, citée sous ce titre)."""
    return not paper.get("arxivId") and not paper.get("doi")


def _title_words(title):
    """Mots d'un titre, sans accents (« K\\"ahler », « K\\"{a}hler » et « Kähler » donnent « kahler ») ni commandes TeX."""
    title = re.sub(r"\\[\"'`^~=.]\s*\{?([A-Za-z])\}?", r"\1", title)
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", re.sub(r"\\[a-zA-Z]+", "", title).replace("$", ""))
                      .encode("ascii", "ignore").decode().lower())


def _shortened(a, b):
    """Titre d'une première version, plus court (« Convexity of the K-energy on the space of K\\"ahler metrics » et
    « … and uniqueness of extremal metrics ») : le plus court est le début du plus long (accents TeX ou non), en fait
    au moins 60 % et 4 mots, mêmes auteurs ; la suite n'annonce ni une autre partie, ni un autre texte, ni un numéro."""
    if not (_surnames(a) & _surnames(b)):
        return False
    x, y = sorted((_title_words(a["title"]), _title_words(b["title"])), key=len)
    if len(x) < 4 or len(x) == len(y) or y[:len(x)] != x or len("".join(x)) < 0.6 * len("".join(y)):
        return False
    rest = " ".join(y[len(x):])
    return not (OTHER_TEXT.search(rest) or re.search(r"\b(?:\d+|part|partie|teil|[ivx]+)\b", rest))


def _people(paper):
    """Noms de famille des auteurs (les 12 premiers), ou None s'il n'y en a pas ou si l'un n'est pas écrit en alphabet
    latin : « Соболев » et « Sobolev » ne se comparent pas."""
    names = [n for n in (paper.get("authors") or [])[:12] if n.split()]
    if not names or not all(_latin(n) for n in names):
        return None
    return {_norm(n.split()[-1]) for n in names}


def _same_titles(a, b):
    """Titres de la même œuvre (à peine différents, abrégés ou complétés), sauf auteurs entièrement différents."""
    x, y = _people(a), _people(b)
    if x and y and not (x & y):
        return False
    x, y = _norm(a["title"]), _norm(b["title"])
    if min(len(x), len(y)) < 12:
        return x == y
    return x == y or difflib.SequenceMatcher(None, x, y).ratio() >= 0.85 or _shortened(a, b) or _completed(a, b)


def _same_people(a, b):
    """Les mêmes auteurs (deux au moins, noms en alphabet latin), et pas un autre texte (« Erratum: … ») : sous le
    même DOI, la même œuvre dont le titre a changé à la publication (« Entanglement entropy and full counting
    statistics for 2d-rotating trapped fermions », publié sous « Rotating trapped fermions in two dimensions… »)."""
    x, y = _people(a), _people(b)
    return bool(x and len(x) >= 2 and x == y) and bool(OTHER_TEXT.search(a["title"])) == bool(OTHER_TEXT.search(b["title"]))


def _compatible(a, b):
    """Même DOI : la même œuvre (prépublication et revue) si les années sont voisines (3 ans au plus) et si les titres
    se rapprochent ou si les auteurs sont les mêmes ; pas deux articles auxquels Semantic Scholar a donné le même DOI
    par erreur (identifiants arXiv différents, auteurs différents, ou titres différents sans les mêmes auteurs)."""
    if a.get("year") and b.get("year") and abs(a["year"] - b["year"]) > 3:
        return False
    if a.get("arxivId") and b.get("arxivId") and a["arxivId"].lower() != b["arxivId"].lower():
        return False  # deux prépublications : deux articles (« part I » et « part II » sous un même DOI)
    return _same_titles(a, b) or _same_people(a, b)


def _same(a, b, ghost=None):
    """Doublons de Semantic Scholar (même article sous deux fiches, titre à peine différent : « anggl(N) » et
    « and gl(N) ») : même année et titres presque identiques, avec les mêmes numéros (« I » et « II », « part 1 »
    et « part 2 », « SU(2) » et « SU(3) » restent deux articles), ou un titre suivi d'un complément ; jamais deux
    identifiants arXiv ou DOI différents, ni deux titres trop courts pour être comparés (« Preface »). Si l'une des
    deux fiches n'a aucun identifiant (`ghost`, à préciser quand ils ont été retirés pour la comparaison) : aussi le
    titre abrégé d'une première version (_shortened)."""
    if (a["year"] or 0) != (b["year"] or 0):
        return False
    for key in ("arxivId", "doi"):
        if a.get(key) and b.get(key) and a[key].lower() != b[key].lower():
            return False
    x, y = _norm(a["title"]), _norm(b["title"])
    if min(len(x), len(y)) < 12:
        return False  # titre court, ou en cyrillique, en chinois… (réduit à presque rien)
    if _completed(a, b):
        return True
    if (_ghost(a) or _ghost(b) if ghost is None else ghost) and _shortened(a, b):
        return True
    if _numbers(a["title"]) != _numbers(b["title"]):
        return False
    if x == y:  # même titre : mêmes auteurs (sauf fiche sans auteurs)
        return bool(_surnames(a) & _surnames(b)) or not (a.get("authors") and b.get("authors"))
    if bool(OTHER_TEXT.search(a["title"])) != bool(OTHER_TEXT.search(b["title"])):
        return False  # « X: erratum » et « X » : titres presque identiques quand X est long, mais deux textes
    return min(len(x), len(y)) > 20 and difflib.SequenceMatcher(None, x, y).ratio() >= 0.9


def limit_for(api_key):
    """Nombre d'articles du graphe : 100 avec une clé d'API Semantic Scholar, 40 sans."""
    return NODES_KEYED if api_key else NODES


def build(arxiv_id, api_key=None):
    """Graphe des papiers liés à l'article arXiv `arxiv_id` (sans version). Les articles affichés qui sont sur
    arXiv y prennent leur titre et leurs auteurs (Semantic Scholar en abîme parfois : « anggl(N) »), puis le
    graphe est recalculé (les doublons se reconnaissent mieux)."""
    origin, candidates, refs_of = fetch(arxiv_id, api_key)
    limit = limit_for(api_key)
    _step("compute")
    _unify_authors(candidates.values())
    data = compute(origin, candidates, refs_of, limit)
    asked = set()
    for _ in range(2):  # un second tour pour les articles qu'aurait fait apparaître le premier
        shown = {p["arxivId"] for p in [*data["nodes"], *data["prior"], *data["derivative"]] if p.get("arxivId")} - asked
        if not shown:
            break
        _step("titles")
        try:
            titles = fetch_titles(sorted(shown))
        except Exception:
            return {**data, "degraded": True}  # arXiv injoignable : titres de Semantic Scholar (graphe non gardé)
        asked |= shown
        for paper in candidates.values():
            if paper.get("arxivId") in titles:
                title, authors = titles[paper["arxivId"]]
                names = [a for a in authors if a][:12]
                if names:
                    paper["authorIds"] = _ids_for(paper, names)
                paper["title"], paper["authors"] = tex_text(title), names or paper["authors"]  # « -- » → « – »…
        _unify_authors(candidates.values())
        _step("compute")
        data = compute(origin, candidates, refs_of, limit)
    if origin.get("unknown") or origin.get("openalexFailed"):
        data["degraded"] = True  # arXiv n'a pas décrit l'article, ou OpenAlex n'a pas donné ses références : pas gardé
    return data


def _origin(arxiv_id):
    try:
        meta = fetch_metadata(arxiv_id)  # titre, auteurs, année : d'après arXiv
        return {"id": f"arXiv:{arxiv_id}", "arxivId": arxiv_id, "doi": meta.doi or None, "title": tex_text(meta.title),
                "year": int(meta.published[:4]) if meta.published[:4].isdigit() else None, "citations": 0, "authors": meta.authors[:12]}
    except Exception:
        return {"id": f"arXiv:{arxiv_id}", "arxivId": arxiv_id, "doi": None, "title": f"arXiv:{arxiv_id}", "year": None, "citations": 0, "authors": [],
                "unknown": True}


def _batch(client, ids, fields, api_key, step):
    """Fiches de Semantic Scholar pour `ids`, par lots de 500 (dans l'ordre ; None pour une fiche inconnue)."""
    found = []
    lots = (len(ids) + 499) // 500
    for start in range(0, len(ids), 500):
        _step(step, start // 500 + 1, lots)
        if not api_key:
            _wait(UNKEYED_PAUSE)  # avec une clé : s2.paced, commun à toute l'application (interruptible aussi)
        batch = ids[start:start + 500]
        answer = _answer(with_retry(s2.paced(lambda: client.post(f"{S2}/paper/batch", params={"fields": fields}, json={"ids": batch}), api_key, _wait),
                                    retry_on=(429, 503, 504), delays=RETRIES, sleep=_wait), bool(api_key))
        if not isinstance(answer, list):
            raise RelatedError("bad-response")
        answer = answer[:len(batch)] + [None] * (len(batch) - len(answer))  # réponse écourtée : fiches inconnues
        found += [item if isinstance(item, dict) else None for item in answer]
    return found




def _ids(item):
    found = item.get("references") if isinstance(item, dict) else None
    return [r["paperId"] for r in found or [] if isinstance(r, dict) and r.get("paperId")]


def _openalex_links(client, arxiv_id, origin, api_key, citing=False):
    """Références (et, avec `citing`, articles qui le citent) d'un article selon OpenAlex, retrouvés chez Semantic
    Scholar : lignes comme celles de /references et /citations. Sert quand Semantic Scholar n'a aucune référence de
    l'article (tout récent : elles arrivent après quelques jours ou semaines), ou ne connaît pas l'article (`citing`).
    `origin["refsFrom"]` = "openalex" si des références servent. ([], [], None) si OpenAlex n'a rien ; s'il refuse
    (budget gratuit du jour épuisé, trop de requêtes) ou ne répond pas : ([], [], "openalex-rate-limited" ou
    "openalex-unavailable")."""
    from . import crosscheck  # crosscheck importe ce module
    step = "openalexAll" if citing else "openalex"  # la page le dit dans la phrase de construction
    _step(step)
    try:
        found = crosscheck.links([f"10.48550/arxiv.{arxiv_id.lower()}", origin.get("doi")], citing=citing, sleep=_wait)
    except httpx.HTTPStatusError as error:
        # 429 : trop de requêtes, ou budget gratuit du jour épuisé (402 possible pour ce dernier)
        return [], [], "openalex-rate-limited" if error.response.status_code in (402, 429) else "openalex-unavailable"
    except (httpx.HTTPError, OSError, ValueError):
        return [], [], "openalex-unavailable"
    prefix = "10.48550/arxiv."
    ids = lambda dois: [f"ARXIV:{d[len(prefix):]}" if d.startswith(prefix) else f"DOI:{d}" for d in dois]  # noqa: E731
    known = lambda dois: [item for item in _batch(client, ids(dois), FIELDS, api_key, step) if item and item.get("paperId")] if dois else []  # noqa: E731
    refs = [{"citedPaper": item} for item in known(found["refs"])]
    cites = [{"citingPaper": item} for item in known(found["cites"])]
    if refs:
        origin["refsFrom"] = "openalex"
    return refs, cites, None


def fetch(arxiv_id, api_key=None):
    """Données de Semantic Scholar : l'article, ses voisins directs (ses références, les articles qui le citent)
    et les articles souvent cités par ces voisins (voisins de second niveau), avec les références de chacun. Sans
    aucune référence chez Semantic Scholar (article tout récent) : celles d'OpenAlex ; article inconnu de Semantic
    Scholar : ses références et ses citations d'après OpenAlex, retrouvées chez Semantic Scholar (_openalex_links)."""
    _step("origin")
    origin = _origin(arxiv_id)
    headers = s2.headers(api_key)
    with httpx.Client(headers=headers, timeout=60) as client:
        pid = f"arXiv:{arxiv_id}"
        _step("references")
        try:
            refs = _get(client, f"{S2}/paper/{pid}/references", api_key, limit=1000, fields=FIELDS).get("data") or []
            known = True
        except RelatedError as error:
            if str(error) != "not-found":
                raise
            refs, known = [], False  # article inconnu de Semantic Scholar (tout récent) : OpenAlex peut-être
        cites = []
        if not known:
            # inconnu de Semantic Scholar : références et citations d'OpenAlex, retrouvées chez Semantic Scholar
            origin["s2Unknown"] = True
            refs, cites, failed = _openalex_links(client, arxiv_id, origin, api_key, citing=True)
            if not refs and not cites:
                raise RelatedError(failed or "not-found")  # OpenAlex en panne : pas « inconnu »
        elif not any(isinstance(r, dict) and isinstance(r.get("citedPaper"), dict) and r["citedPaper"].get("paperId") for r in refs):
            found, _, failed = _openalex_links(client, arxiv_id, origin, api_key)
            refs = found or refs
            if failed:
                origin["openalexFailed"] = failed  # graphe sans ses références : dit sur la page, pas gardé
        if known:
            if not api_key:
                _wait(UNKEYED_PAUSE)
            _step("citations")
            cites = _get(client, f"{S2}/paper/{pid}/citations", api_key, limit=1000, fields=FIELDS).get("data") or []
        candidates = {}
        for rel, rows, key in (("ref", refs, "citedPaper"), ("cite", cites, "citingPaper")):
            for row in rows:
                raw = row.get(key) if isinstance(row, dict) else None
                if len(candidates) >= CANDIDATES:
                    break
                if isinstance(raw, dict) and raw.get("paperId") and raw["paperId"] not in candidates:
                    candidates[raw["paperId"]] = {**_paper(raw), "rel": rel}
        origin["refs"] = [c for c in candidates if candidates[c]["rel"] == "ref"]
        origin["citations"] = sum(1 for c in candidates.values() if c["rel"] == "cite")
        origin["citationsCapped"] = len(cites) >= 1000  # Semantic Scholar (ou le repli OpenAlex) n'en rend que 1000
        ids = list(candidates)
        refs_of = {key: _ids(item) for key, item in zip(ids, _batch(client, ids, "paperId,references.paperId", api_key, "neighbours"))}
        # second niveau : cités par au moins trois voisins directs (les plus cités d'entre eux)
        counts = {}
        for key in ids:
            for ref in set(refs_of[key]):
                if ref not in candidates:
                    counts[ref] = counts.get(ref, 0) + 1
        second = sorted((r for r, n in counts.items() if n >= 3), key=lambda r: -counts[r])[:SECOND]
        for key, item in zip(second, _batch(client, second, f"{FIELDS},references.paperId", api_key, "second")):
            if item and item.get("paperId"):
                candidates[key] = {**_paper({**item, "paperId": key}), "rel": "second"}
                refs_of[key] = _ids(item)
    return origin, candidates, refs_of


def _share(shared, a, b, power=0.5):
    """Part commune rapportée aux deux tailles (indice de Salton pour power = 1/2)."""
    return shared / (a * b) ** power if shared and a and b else 0.0


def _merge(origin, candidates, refs_of):
    """Doublons regroupés avant le calcul : chaque groupe garde une fiche (de préférence celle d'arXiv, puis un
    voisin direct, puis la plus citée), qui reçoit les références de toutes et les citations faites à chacune ;
    les autres fiches de l'article lui-même disparaissent. D'abord par identifiant, quelle que soit l'année (une
    prépublication et sa version en revue n'ont pas toujours la même) : même identifiant arXiv, ou même DOI (casse
    ignorée) avec des titres ou des auteurs compatibles (_compatible) ; puis par année (un doublon sans identifiant commun a la même)."""
    alias = {}  # fiche → fiche gardée (None : l'article lui-même)
    me = {**origin, "doi": None}
    origin_doi = (origin.get("doi") or "").lower()
    for key, paper in candidates.items():
        if (paper.get("arxivId") == origin["arxivId"] or _same({**paper, "arxivId": None, "doi": None}, me, ghost=_ghost(paper))
                or origin_doi and (paper.get("doi") or "").lower() == origin_doi and _compatible(paper, origin)):
            alias[key] = None
    order = sorted((k for k in candidates if k not in alias), key=lambda k: (not candidates[k].get("arxivId"),
                   candidates[k]["rel"] == "second", -(candidates[k]["citations"] or 0)))
    kept, by_year, by_id = {}, {}, {}  # by_id : (« arxiv » ou « doi », identifiant) → fiche gardée
    idents = lambda p: [(f, (p.get(k) or "").lower()) for f, k in (("arxiv", "arxivId"), ("doi", "doi")) if p.get(k)]  # noqa: E731
    for key in order:
        paper = candidates[key]
        twin = by_id.get(("arxiv", (paper.get("arxivId") or "").lower())) if paper.get("arxivId") else None
        if twin is None and paper.get("doi"):
            twin = by_id.get(("doi", paper["doi"].lower()))
            twin = twin if twin is not None and _compatible(paper, kept[twin]) else None
        bucket = by_year.setdefault(paper["year"] or 0, [])
        if twin is None:
            twin = next((k for k in bucket if _same(paper, kept[k])), None)
        if twin is None:
            kept[key] = {**paper}
            bucket.append(key)
            for ident in idents(paper):
                by_id.setdefault(ident, key)
            continue
        alias[key] = twin
        main = kept[twin]
        main["citations"] = max(main["citations"] or 0, paper["citations"] or 0)
        if main["rel"] == "second" and paper["rel"] != "second" or paper["rel"] == "cite":
            main["rel"] = paper["rel"]  # lien direct avec l'article ; « cite » l'emporte (co-citations, travaux dérivés)
        for field in ("arxivId", "doi"):
            main[field] = main.get(field) or paper.get(field)
        for ident in idents(main):
            by_id.setdefault(ident, twin)
    to = lambda k: alias.get(k, k)
    refs = {}
    for key, found in refs_of.items():
        target = to(key)
        if target is not None:
            refs.setdefault(target, set()).update(r for r in map(to, found) if r is not None and r != target)
    origin_refs = {r for r in map(to, origin["refs"]) if r is not None}
    return kept, refs, origin_refs


def compute(origin, candidates, refs_of, limit=None):
    """Proximité de chaque candidat avec l'article, rapportée à la taille des listes (un classique cité partout
    n'écrase pas un travail proche) : références communes rapportées aux deux listes de références (indice de
    Salton), co-citations aux citations des deux articles (moins fortement : les classiques restent présents),
    un peu plus pour un lien direct ; poids réglés pour retrouver au mieux les graphes de Connected Papers.
    Les plus proches forment le graphe ; à côté, les travaux antérieurs (les plus cités par le graphe) et
    dérivés (ceux qui citent le plus d'articles du graphe). `limit` : taille du graphe (NODES par défaut)."""
    limit = limit or NODES
    candidates, refs_of, origin_refs = _merge(origin, candidates, refs_of)
    citers = [c for c in candidates if candidates[c]["rel"] == "cite"]
    for key, paper in candidates.items():
        own = refs_of.get(key, set())
        coupling = len(own & origin_refs)                                   # références communes avec l'article
        cocited = sum(1 for citer in citers if key in refs_of.get(citer, ()))  # cités ensemble
        closeness = (_share(coupling, len(own), len(origin_refs)) + _share(cocited, max(paper["citations"], cocited), origin["citations"], COCITED)
                     + (DIRECT if paper["rel"] != "second" else 0))
        paper["score"] = round(100 * closeness, 1)
        paper["coupling"], paper["cocited"] = coupling, cocited
    ranked = sorted(candidates.values(), key=lambda p: (-p["score"], -p["citations"]))
    nodes, others = [], []
    for paper in ranked:
        (nodes if len(nodes) < limit and paper["score"] > 0 else others).append(paper)
    # liens : tous, mais seuls les plus forts de chaque article (références communes rapportées aux deux listes,
    # ou l'un cite l'autre) sont dessinés d'emblée, pour que le graphe reste lisible ; les autres apparaissent quand
    # on choisit l'un des deux articles. `strength` (références communes, + 3 si citation) règle la distance
    pairs = {}
    for a, b in itertools.combinations(nodes, 2):
        ra, rb = refs_of.get(a["id"], set()), refs_of.get(b["id"], set())
        direct = b["id"] in ra or a["id"] in rb
        strength = len(ra & rb) + (3 if direct else 0)
        if strength >= 3:
            pairs[a["id"], b["id"]] = (_share(len(ra & rb), len(ra), len(rb)) + (0.2 if direct else 0), strength)
    in_graph = [n["id"] for n in nodes]
    kept = set()
    for node in in_graph:
        mine = sorted((pair for pair in pairs if node in pair), key=lambda pair: -pairs[pair][0])
        kept.update(mine[:EDGES])
    edges = [[a, b, pairs[a, b][1], int((a, b) in kept)] for a, b in pairs]
    # antérieurs : cités par le plus d'articles du graphe (l'article compris) ; dérivés : citent le plus d'articles du graphe
    cited_by = {p["id"]: [n for n in in_graph if p["id"] in refs_of.get(n, ())] + (["origin"] if p["id"] in origin_refs else []) for p in others}
    citing = {p["id"]: [n for n in in_graph if n in refs_of.get(p["id"], ())] + (["origin"] if p["rel"] == "cite" else []) for p in others}
    def side(links, keep):
        found = [{**p, "links": links[p["id"]]} for p in others if keep(p) and len(links[p["id"]]) >= 2]
        return sorted(found, key=lambda p: (-len(p["links"]), -p["citations"]))[:SIDE_KEYED if limit > NODES else SIDE]
    prior = side(cited_by, lambda p: p["rel"] != "cite")
    derivative = side(citing, lambda p: p["rel"] == "cite")
    origin = {k: v for k, v in origin.items() if k != "refs"}
    return {"format": FORMAT, "limit": limit, "origin": origin, "nodes": nodes, "edges": edges, "prior": prior, "derivative": derivative,
            "candidates": len(candidates), "withReferences": sum(1 for k in candidates if refs_of.get(k))}


def _cached(arxiv_id, since=None):
    with db.connect() as connection:
        row = connection.execute(
            f"SELECT data, built_at FROM related_graphs WHERE arxiv_id = ? AND built_at > datetime('now', '-{KEEP_DAYS} days')"
            + (" AND built_at >= ?" if since else ""), (arxiv_id, *([since] if since else []))).fetchone()
    data = json.loads(row["data"]) if row else None
    if not data or data.get("format") != FORMAT:
        return None  # absent, ou construit par une version précédente (sans tous les liens, ou sans travaux antérieurs et dérivés)
    return {**data, "builtAt": row["built_at"]}


def _enough(found, api_key):
    """Graphe gardé assez grand pour la limite d'aujourd'hui : construit avec une limite au moins égale (ceux d'avant
    la limite de 100 n'en disent rien : 40), ou qui ne l'avait pas atteinte (pas plus de candidats proches). Sinon
    (clé d'API ajoutée depuis) il est reconstruit à l'ouverture, à 100 articles."""
    limit = found.get("limit") or NODES
    return limit >= limit_for(api_key) or len(found.get("nodes") or []) < limit


def kept(arxiv_id):
    """Graphe gardé de l'article (avec « builtAt »), ou None."""
    _ensure()
    return _cached(normalize(arxiv_id))


def normalize(arxiv_id):
    """Identifiant tel que Semantic Scholar et la bibliothèque l'écrivent : sans la sous-catégorie des anciens
    identifiants (math.DG/0404494 → math/0404494)."""
    return re.sub(r"^([a-z-]+)\.[A-Z]{2}/", r"\1/", arxiv_id)


def graph(arxiv_id, api_key=None, refresh=False):
    """Graphe gardé (moins de 15 jours), sinon construit et gardé ; un seul construit à la fois (une demande
    arrivée pendant ce temps pour le même article reprend celui qui vient d'être fait)."""
    _ensure()
    arxiv_id = normalize(arxiv_id)
    smaller = None  # graphe gardé, mais trop petit pour la limite d'aujourd'hui : rendu si l'agrandir échoue
    if not refresh and (found := _cached(arxiv_id)):
        if _enough(found, api_key):
            return found
        refresh, smaller = True, found  # clé ajoutée depuis : reconstruit à 100
    asked = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
    if getattr(_current, "job", None) is None:
        if not _lock.acquire(timeout=90):
            raise RelatedError("busy")
    else:  # en arrière-plan : attente d'un autre graphe en construction, annulable
        while not _lock.acquire(timeout=0.5):
            _step("waiting")
    try:
        if found := _cached(arxiv_id, since=None if not refresh else asked):
            return found  # construit par une autre demande pendant l'attente
        try:
            data = build(arxiv_id, api_key)
        except (RelatedError, httpx.HTTPError):
            if smaller:  # Semantic Scholar ou le réseau en panne : le graphe gardé plutôt qu'une erreur (réessayé ensuite)
                return smaller
            raise
        _step("compute")  # annulée entre-temps : rien n'est gardé
        if data.get("degraded") or not data["nodes"]:
            if smaller:
                return smaller
            return {**data, "builtAt": None}  # incomplet (arXiv injoignable) ou vide (article trop récent) : pas gardé
        with db.connect() as connection:
            connection.execute("INSERT INTO related_graphs (arxiv_id, data, built_at) VALUES (?, ?, datetime('now')) "
                               "ON CONFLICT(arxiv_id) DO UPDATE SET data = excluded.data, built_at = excluded.built_at",
                               (arxiv_id, json.dumps(data, ensure_ascii=False)))
            built = connection.execute("SELECT built_at FROM related_graphs WHERE arxiv_id = ?", (arxiv_id,)).fetchone()["built_at"]
        return {**data, "builtAt": built}
    finally:
        _lock.release()


def start(arxiv_id, api_key=None, refresh=False, kept=False):
    """Graphe gardé : rendu tout de suite ; sinon construit en arrière-plan (la page suit status()). Une demande
    pour un article déjà en construction suit celle-ci. `kept` : rien n'est lancé s'il n'y a pas de graphe gardé."""
    _ensure()
    arxiv_id = normalize(arxiv_id)
    if not refresh and (found := _cached(arxiv_id)) and (kept or _enough(found, api_key)):
        return {"id": arxiv_id, "state": "done", "graph": found}
    if kept:
        return {"id": arxiv_id, "state": "none"}
    with _jobs_lock:
        now = time.monotonic()
        for key in [k for k, j in _jobs.items() if j.ended and now - j.ended > FORGET]:
            del _jobs[key]
        job = _jobs.get(arxiv_id)
        if job and job.state == "building":
            return job.view()
        if sum(1 for j in _jobs.values() if j.state == "building") >= MAX_BUILDING:
            return {"id": arxiv_id, "state": "error", "code": "busy"}  # la page le dit (« un autre graphe… »)
        job = _jobs[arxiv_id] = Job(arxiv_id)
    threading.Thread(target=_run, args=(job, api_key, refresh), daemon=True, name=f"related {arxiv_id}").start()
    return job.view()


def _run(job, api_key, refresh):
    _current.job = job
    try:
        result = graph(job.arxiv_id, api_key, refresh)
        if not job.cancel.is_set():
            job.result, job.state = result, "done"
    except Cancelled:
        pass
    except Exception as error:
        if not job.cancel.is_set():  # annulée : l'erreur arrivée ensuite n'est plus montrée
            # imprévu : dit à la page plutôt qu'une construction sans fin
            job.error = str(error) if isinstance(error, RelatedError) else "network" if isinstance(error, httpx.HTTPError) \
                else f"{type(error).__name__}: {error}"[:300]
            job.state = "error"
    finally:
        job.ended = time.monotonic()
        _current.job = None


def status(arxiv_id):
    job = _jobs.get(normalize(arxiv_id))
    return job.view() if job else {"id": normalize(arxiv_id), "state": "none"}


def cancel(arxiv_id):
    """Annulée tout de suite pour la page ; le fil s'arrête au prochain point de contrôle, sans rien garder."""
    job = _jobs.get(normalize(arxiv_id))
    if job and job.state == "building":
        job.cancel.set()
        job.state = "cancelled"
    return job.view() if job else {"id": normalize(arxiv_id), "state": "none"}


def annotate(data):
    """Articles déjà dans la bibliothèque (ou seulement lus) : marqués, avec leur identifiant ; thèmes du graphe
    (calculés à chaque fois depuis les liens gardés : quelques millisecondes, valables aussi pour les graphes gardés
    avant leur arrivée)."""
    data["themes"], rank = themes.themes(data.get("nodes", []), data.get("edges", []))
    for node in data.get("nodes", []):
        node["theme"] = rank.get(node["id"])
    arxiv_id = data["origin"].get("arxivId")
    chosen = aithemes.stored(normalize(arxiv_id), data) if arxiv_id else None
    data.pop("aiThemes", None)
    for node in data.get("nodes", []):
        node.pop("aiTheme", None)
    if chosen:  # thèmes choisis par l'assistant pour ce graphe (à la demande de l'utilisateur) : à côté des automatiques
        data["aiThemes"] = {"themes": chosen["themes"], "model": chosen["model"], "createdAt": chosen["createdAt"], "language": chosen["language"]}
        for node in data.get("nodes", []):
            node["aiTheme"] = chosen["rank"].get(node["id"])
    with db.connect() as connection:
        papers = connection.execute("SELECT id, arxiv_id, in_library FROM papers WHERE archived_of IS NULL").fetchall()
    library = {r["arxiv_id"]: r["id"] for r in papers if r["in_library"]}
    read = {r["arxiv_id"]: r["id"] for r in papers}
    for paper in [data["origin"], *data["nodes"], *data.get("prior", []), *data.get("derivative", [])]:
        arxiv = paper.get("arxivId")
        paper["libraryId"] = library.get(arxiv) if arxiv else None
        paper["readId"] = read.get(arxiv) if arxiv else None
    return data
