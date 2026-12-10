"""Contrôle des fiches de Semantic Scholar sur une seconde source, OpenAlex (« Copier pour une IA »).

Chaque article qui a un DOI, ou un identifiant arXiv (DOI 10.48550/arXiv.…), est comparé à la fiche d'OpenAlex de ce
DOI (requêtes par lots de 50 DOI) : même œuvre (titres compatibles, ou mêmes auteurs si le titre a changé à la
publication), année (sauf une prépublication d'arXiv publiée de 1 à 6 ans plus tard), nombre d'auteurs, citations. Les écarts forts sont signalés, jamais corrigés en silence. Un DOI qu'OpenAlex ne connaît pas est vérifié
auprès de doi.org ; un DOI introuvable, ou qui désigne une autre œuvre chez OpenAlex, est remplacé seulement si une
recherche par titre dans OpenAlex confirme un autre DOI (même titre, auteurs en commun, année voisine), et le
remplacement est signalé. Fiches d'OpenAlex, réponses de doi.org et recherches par titre gardées en mémoire le temps
de la session (pas les pannes) : une nouvelle copie ne refait pas les requêtes.

Coût : sans clé, OpenAlex accorde 0,10 $ par jour ; un lot de 50 DOI coûte 0,0001 $, une recherche par titre 0,001 $.
"""

import difflib
import threading
from urllib.parse import quote

import httpx

from .arxiv import with_retry
from .config import USER_AGENT
from .related import _norm, _same_people, _same_titles

OPENALEX = "https://api.openalex.org/works"
HANDLES = "https://doi.org/api/handles/"
FIELDS = "doi,display_name,publication_year,cited_by_count,authorships,abstract_inverted_index"
MAX_HANDLES = 20   # DOI inconnus d'OpenAlex vérifiés auprès de doi.org, au plus, par copie
MAX_SEARCHES = 10  # recherches par titre (DOI à remplacer), au plus, par copie
_works = {}        # doi en minuscules → fiche d'OpenAlex, ou None (inconnue) : la session durant
_handles = {}      # doi → True / False (connu ou non de doi.org) : la session durant (pas les pannes)
_searched = {}     # (doi douteux, titre, année) → DOI confirmé par une recherche par titre, ou None : la session durant (pas les pannes)
_lock = threading.Lock()


def _reset():
    """Mémoire de la session vidée (essais)."""
    with _lock:
        _works.clear()
        _handles.clear()
        _searched.clear()


def doi_of(paper):
    """DOI à contrôler : le sien, sinon celui qu'arXiv donne à ses prépublications."""
    if paper.get("doi"):
        return paper["doi"].lower()
    return f"10.48550/arxiv.{paper['arxivId'].lower()}" if paper.get("arxivId") else None


def _client():
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30)


def works(dois):
    """{doi: fiche d'OpenAlex ou None} des DOI demandés (minuscules), par lots de 50 ; OSError/httpx en cas de panne."""
    wanted = [d for d in dict.fromkeys(d.lower() for d in dois if d) if "|" not in d and "," not in d]
    with _lock:
        missing = [d for d in wanted if d not in _works]
    found = {}
    if missing:
        with _client() as client:
            for start in range(0, len(missing), 50):
                chunk = missing[start:start + 50]
                response = with_retry(lambda: client.get(OPENALEX, params={"filter": "doi:" + "|".join(chunk), "per-page": 100,
                                                                            "select": FIELDS}), retry_on=(429, 503, 504))
                response.raise_for_status()
                for work in response.json().get("results") or []:
                    doi = str(work.get("doi") or "").lower().removeprefix("https://doi.org/") if isinstance(work, dict) else ""
                    if doi in chunk and doi not in found:
                        found[doi] = work
                found.update({d: None for d in chunk if d not in found})
        with _lock:
            _works.update(found)
    with _lock:
        return {d: _works.get(d) for d in wanted}


def _doi(item):
    return str(item["doi"]).lower().removeprefix("https://doi.org/") if isinstance(item, dict) and item.get("doi") else None


def links(dois, citing=False, limit=1000, sleep=None):
    """Liens d'une œuvre selon OpenAlex, en DOI (minuscules) : {"refs": ses références, "cites": les œuvres qui la
    citent (seulement avec `citing`)}, au plus `limit` de chaque, dans l'ordre d'OpenAlex. L'œuvre est la première
    des `dois` qu'il connaît avec des références (sinon la première qu'il connaît). Repli du graphe des articles liés
    quand Semantic Scholar n'a pas les références d'un article tout récent, ou ne connaît pas l'article. Une requête
    pour l'œuvre, une par lot de 50 références, une par page de 200 citations ; celles sans DOI (livres anciens…)
    sont laissées. Panne : httpx/OSError/ValueError. `sleep` : attente entre deux essais (annulable)."""
    with _client() as client:
        def get(params):
            response = with_retry(lambda: client.get(OPENALEX, params=params), retry_on=(429, 503, 504), sleep=sleep)
            response.raise_for_status()
            return response.json()
        work, listed = None, []
        for doi in dict.fromkeys(d.lower() for d in dois if d and "|" not in d and "," not in d):
            found = next(iter(get({"filter": f"doi:{doi}", "select": "id,referenced_works"}).get("results") or []), None)
            if not isinstance(found, dict):
                continue
            work = work or found
            listed = [str(w).rsplit("/", 1)[-1] for w in found.get("referenced_works") or [] if isinstance(w, str)]
            if listed:
                work = found
                break
        listed = list(dict.fromkeys(w for w in listed if w[:1] == "W" and w[1:].isdigit()))[:limit]
        found = {}
        for start in range(0, len(listed), 50):
            for item in get({"filter": "openalex_id:" + "|".join(listed[start:start + 50]), "per-page": 100, "select": "id,doi"}).get("results") or []:
                if _doi(item):
                    found[str(item.get("id") or "").rsplit("/", 1)[-1]] = _doi(item)
        cites = []
        wid = str((work or {}).get("id") or "").rsplit("/", 1)[-1]
        cursor = "*" if citing and wid[:1] == "W" and wid[1:].isdigit() else None
        while cursor and len(cites) < limit:
            page = get({"filter": f"cites:{wid}", "per-page": 200, "cursor": cursor, "select": "id,doi"})
            results = page.get("results") or []
            cites += [_doi(item) for item in results if _doi(item)]
            cursor = (page.get("meta") or {}).get("next_cursor") if results else None
    return {"refs": [found[w] for w in listed if w in found], "cites": list(dict.fromkeys(cites))[:limit]}


def abstract_of(work):
    """Résumé d'une fiche d'OpenAlex (index inversé des mots remis en ordre), ou ""."""
    index = work.get("abstract_inverted_index") if isinstance(work, dict) else None
    if not isinstance(index, dict):
        return ""
    words = sorted((p, word) for word, places in index.items() if isinstance(places, list) for p in places if isinstance(p, int))
    return " ".join(" ".join(word for _, word in words).split())


def _as_paper(work):
    """Fiche d'OpenAlex sous la forme d'un article du graphe (pour _same_titles et _same_people)."""
    names = [str((a.get("author") or {}).get("display_name") or "") for a in work.get("authorships") or [] if isinstance(a, dict)]
    return {"title": str(work.get("display_name") or ""), "year": work.get("publication_year"), "authors": [n for n in names if n]}


def _same_work(paper, work):
    """Même œuvre : titres compatibles, quelle que soit l'année (elle est comparée à part) ; ou titre changé à la
    publication, avec les mêmes auteurs, à six ans au plus (prépublication d'arXiv et revue)."""
    other = _as_paper(work)
    if _same_titles(paper, other):
        return True
    return bool(paper.get("year") and other["year"] and abs(paper["year"] - other["year"]) <= 6 and _same_people(paper, other))


def _registered(client, doi):
    """True si doi.org connaît le DOI, False s'il ne le connaît pas, None si on ne sait pas (réponse inattendue)."""
    response = client.get(HANDLES + quote(doi, safe="/()"))  # « # » ou « ? » d'un DOI : pas une ancre ni une requête
    if response.status_code == 404:
        return False
    if response.status_code == 200:
        code = response.json().get("responseCode")
        return True if code == 1 else False if code == 100 else None
    return None


def _search(client, paper):
    """DOI confirmé par OpenAlex pour cet article (recherche par titre, même œuvre), ou None."""
    title = " ".join(str(paper.get("title") or "").replace("|", " ").replace(",", " ").split())
    if len(_norm(title)) < 12:
        return None
    params = {"search": title, "per-page": 5, "select": FIELDS}
    if paper.get("year"):
        params["filter"] = f"publication_year:{paper['year'] - 2}-{paper['year'] + 2}"
    response = with_retry(lambda: client.get(OPENALEX, params=params), retry_on=(429, 503, 504))
    response.raise_for_status()
    for work in response.json().get("results") or []:
        doi = str(work.get("doi") or "").lower().removeprefix("https://doi.org/")
        x, y = _norm(paper["title"]), _norm(str(work.get("display_name") or ""))
        if doi and _same_work(paper, work) and difflib.SequenceMatcher(None, x, y).ratio() >= 0.9:
            with _lock:
                if _works.get(doi) is None:  # inconnue au lot (ou pas encore demandée) : la fiche trouvée
                    _works[doi] = work
            return doi
    return None


def _diverge(a, b):
    """Écart fort entre deux nombres de citations (4526 et 1 ; pas 120 et 150)."""
    low, high = sorted((a or 0, b or 0))
    return high - low >= 50 and high >= 3 * (low + 1)


def check(papers):
    """({id: {"notes": [...], "doi": DOI à afficher}}, échec). Notes : {"kind": "citations"|"year"|"authors", "s2",
    "openalex"}, {"kind": "other-work", "title"} (le DOI désigne une autre œuvre chez OpenAlex), {"kind": "invalid"}
    (doi.org ne le connaît pas), {"kind": "replaced", "old", "new"}. Échec : OpenAlex injoignable (rien de contrôlé)."""
    targets = {p["id"]: doi_of(p) for p in papers if doi_of(p)}
    try:
        found = works(targets.values())
    except (httpx.HTTPError, OSError, ValueError):
        return {}, True
    result = {}
    handles = searches = 0
    with _client() as client:
        for paper in papers:
            doi = targets.get(paper["id"])
            if not doi:
                continue
            notes, shown = [], paper.get("doi")
            work = found.get(doi)
            wrong = None  # raison de chercher un autre DOI
            if work is None and paper.get("doi") and (doi in _handles or handles < MAX_HANDLES):
                if doi not in _handles:
                    handles += 1
                    try:
                        known = _registered(client, doi)
                        if known is not None:
                            with _lock:
                                _handles[doi] = known
                    except (httpx.HTTPError, ValueError):
                        pass
                if _handles.get(doi) is False:
                    wrong = {"kind": "invalid"}
            elif work is not None and not _same_work(paper, work):
                wrong = {"kind": "other-work", "title": str(work.get("display_name") or "")}
            if wrong and paper.get("doi"):
                asked = (doi, _norm(str(paper.get("title") or "")), paper.get("year"))  # même DOI faux, autre article : autre recherche
                new = _searched.get(asked)
                if asked not in _searched and searches < MAX_SEARCHES:
                    searches += 1
                    try:
                        new = _search(client, paper)
                        with _lock:
                            _searched[asked] = new
                    except (httpx.HTTPError, ValueError):
                        new = None
                if new and new != doi:
                    notes.append({"kind": "replaced", "old": paper["doi"], "new": new, "why": wrong["kind"]})
                    shown = new
                    work = _works.get(new)
                else:
                    notes.append(wrong)
                    work = None
            elif wrong:
                work = None  # DOI d'arXiv : rien à remplacer, rien à comparer
            if work is not None:
                year, later = paper.get("year"), work.get("publication_year")
                published = paper.get("arxivId") and year and later and 1 <= later - year <= 6  # prépublication, puis revue
                if year and later and abs(year - later) >= 2 and not published:
                    notes.append({"kind": "year", "s2": year, "openalex": later})
                count = len(work.get("authorships") or [])
                mine = len(paper.get("authors") or [])
                if count and mine and min(count, 12) != min(mine, 12):
                    notes.append({"kind": "authors", "s2": mine, "openalex": count})
                if paper.get("citations") is not None and _diverge(paper["citations"], work.get("cited_by_count")):
                    notes.append({"kind": "citations", "s2": paper.get("citations") or 0, "openalex": work.get("cited_by_count") or 0})
            if notes or shown != paper.get("doi"):
                result[paper["id"]] = {"notes": notes, "doi": shown}
    return result, False
