"""Graphe des papiers liés mis en texte (Markdown), à coller dans une conversation avec une IA (bouton « Copier pour une
IA » de l'onglet Papiers liés). Rien n'est envoyé à une IA ici : le texte va dans le presse-papiers, l'utilisateur le
colle où il veut (claude.ai, ChatGPT, Le Chat, Claude Code…).

Contenu : l'article d'origine (avec son résumé), les thèmes affichés (automatiques ou choisis par l'IA) et leurs articles
(auteurs, année, titre, identifiants, citations, proximité, lien direct, articles les plus liés), les travaux antérieurs
et dérivés, puis une sélection de 15 articles (20 pour un graphe de plus de 40) avec leur résumé.

Sélection : importance d'un article = moitié proximité avec l'article d'origine, moitié citations par an depuis sa
parution (échelle logarithmique), chacune rapportée au maximum du graphe : un article récent déjà cité passe devant un
classique que l'IA connaît sans doute déjà, un classique très cité reste haut. Poids d'un thème = somme de l'importance de ses articles. Chaque
vrai thème reçoit d'abord une place (les plus lourds d'abord, s'il y a moins de places que de thèmes), puis les places
restantes vont une à une au thème de plus grand poids / (places déjà reçues + 1) (méthode de D'Hondt), sans dépasser
sa taille ; dans chaque thème, les articles les plus importants.

Résumés : ceux de la bibliothèque, sinon d'arXiv (une requête pour tous), sinon de Semantic Scholar (une requête pour le
reste), sinon d'OpenAlex d'après le DOI (une requête : Semantic Scholar n'en a pas pour beaucoup d'articles anciens
publiés en revue) ; gardés en mémoire le temps de la session. Réseau en panne : le texte part sans les résumés manquants.
"""

import math
import threading
import time

import httpx

from . import crosscheck, db, s2
from .arxiv import fetch_latest, with_retry

SMALL, LARGE = 15, 20  # articles avec résumé : 15 pour un graphe de 40 articles au plus, 20 au-delà
_abstracts = {}        # identifiant (S2 ou « arXiv:… ») → résumé, ou "" (aucun) : la session durant
_lock = threading.Lock()

TEXT = {
    "fr": {
        "title": "Papiers liés à « {title} »",
        "openalexLinks": (" Semantic Scholar ne connaissait pas encore l'article d'origine : ses références et les "
                          "articles qui le citent viennent d'OpenAlex ; ceux sans DOI manquent."),
        "openalexRefs": (" Les références de l'article d'origine viennent d'OpenAlex : Semantic Scholar ne les avait pas "
                         "encore (article récent) ; celles sans DOI manquent."),
        "intro": ("Graphe des articles les plus proches de l'article d'origine ci-dessous, construit par arXivReader{date} "
                  "d'après Semantic Scholar. Proximité d'un article : références communes avec l'article d'origine et "
                  "articles qui les citent ensemble (co-citations), rapportées à la taille des listes, plus un peu pour un "
                  "lien direct (score sans maximum fixe : plus il est grand, plus l'article est proche). Deux articles "
                  "sont liés quand ils ont au moins trois références communes ou que l'un cite l'autre. {n} articles, "
                  "répartis en thèmes {themes}. Identifiants : arXiv, DOI, sinon Semantic Scholar (S2, "
                  "semanticscholar.org/paper/<identifiant>)."),
        "limits": ("Contenu fourni : les résumés de {k} articles, joints à la fin avec leur source, et celui de l'article "
                   "d'origine ; pour tous les autres articles, seuls le titre et les métadonnées. Un résumé est une annonce "
                   "des auteurs, pas un énoncé vérifié."),
        "built": " le {date}", "auto": "automatiques (grappes de liens, nommées d'après les titres)",
        "ai": "choisis par l'IA ({model})", "none": "(aucun thème distinct : un seul domaine)",
        "origin": "Article d'origine", "themes": "Articles par thème", "articles": "Articles du graphe",
        "count": "{n} articles", "central": "article central : {key}",
        "general": "Général (références de fond)", "others": "Autres", "around": "Autour de {who}",
        "citations": "{n} citations", "closeness": "proximité {score}", "cites": "cité par l'article d'origine",
        "cited": "cite l'article d'origine", "linked": "liés : {keys}", "library": "dans la bibliothèque",
        "prior": "Travaux antérieurs (les plus cités par les articles du graphe)",
        "derivative": "Travaux dérivés (ceux qui citent le plus d'articles du graphe)",
        "by": "cité par {n} articles du graphe", "citing": "cite {n} articles du graphe",
        "selection": "Sélection avec résumés",
        "rule": ("{k} articles choisis ainsi : importance d'un article = moitié proximité avec l'article d'origine, moitié "
                 "citations par an depuis sa parution (échelle logarithmique), chacune rapportée au maximum du graphe ; chaque thème reçoit des places "
                 "selon son poids (somme de l'importance de ses articles), au moins une par thème, puis ses articles les "
                 "plus importants."),
        "checked": ("Chaque article qui a un DOI ou un identifiant arXiv a été comparé à sa fiche OpenAlex : les écarts "
                    "forts (année, nombre d'auteurs, citations, DOI attribué à une autre œuvre) sont signalés tels quels "
                    "(« écart OpenAlex »), sans correction ; seul un DOI introuvable ou attribué à une autre œuvre est "
                    "remplacé, quand OpenAlex en confirme un autre, et c'est indiqué."),
        "unchecked": "Comparaison avec OpenAlex impossible (service injoignable) : aucune fiche n'a été contrôlée.",
        "notes": {"citations": "écart OpenAlex : {s2} citations selon Semantic Scholar, {openalex} selon OpenAlex",
                  "year": "écart OpenAlex : année {s2} selon Semantic Scholar, {openalex} selon OpenAlex",
                  "authors": "écart OpenAlex : {s2} auteurs selon Semantic Scholar, {openalex} selon OpenAlex",
                  "other-work": "DOI douteux : OpenAlex l'attribue à « {title} »",
                  "invalid": "DOI introuvable sur doi.org",
                  "replaced": "DOI corrigé : Semantic Scholar donnait {old} ({why}), OpenAlex confirme celui-ci"},
        "why": {"invalid": "introuvable sur doi.org", "other-work": "attribué à une autre œuvre par OpenAlex"},
        "pinned": "épinglé par le lecteur", "pins": " Les articles épinglés par le lecteur ({n}) sont inclus d'office.",
        "theme": "thème : {name}", "noabstract": "(résumé non disponible)", "source": "résumé : {source}",
        "sources": {"library": "bibliothèque", "arxiv": "arXiv", "s2": "Semantic Scholar",
                    "openalex": "OpenAlex, reconstruit d'un index de mots (formules possiblement abîmées)"},
    },
    "en": {
        "title": "Papers related to \"{title}\"",
        "openalexLinks": (" Semantic Scholar did not know the origin paper yet: its references and the papers citing "
                          "it come from OpenAlex; those without a DOI are missing."),
        "openalexRefs": (" The references of the origin paper come from OpenAlex: Semantic Scholar did not have them yet "
                         "(recent paper); those without a DOI are missing."),
        "intro": ("Graph of the papers closest to the origin paper below, built by arXivReader{date} from Semantic Scholar. "
                  "Closeness of a paper: references shared with the origin paper and papers citing both (co-citations), "
                  "relative to the lengths of the lists, plus a little for a direct link (score without a fixed maximum: "
                  "the higher, the closer). Two papers are linked when they share at least three references or one cites "
                  "the other. {n} papers, grouped into themes {themes}. Identifiers: arXiv, DOI, otherwise Semantic "
                  "Scholar (S2, semanticscholar.org/paper/<identifier>)."),
        "limits": ("Content given: the abstracts of {k} papers, at the end with their source, and that of the origin paper; "
                   "for all the other papers, only the title and the metadata. An abstract is an announcement by the "
                   "authors, not a checked statement."),
        "built": " on {date}", "auto": "found automatically (link clusters, named from the titles)",
        "ai": "chosen by AI ({model})", "none": "(no distinct theme: a single field)",
        "origin": "Origin paper", "themes": "Papers by theme", "articles": "Papers of the graph",
        "count": "{n} papers", "central": "central paper: {key}",
        "general": "General (background references)", "others": "Others", "around": "Around {who}",
        "citations": "{n} citations", "closeness": "closeness {score}", "cites": "cited by the origin paper",
        "cited": "cites the origin paper", "linked": "linked: {keys}", "library": "in the library",
        "prior": "Prior works (most cited by the papers of the graph)",
        "derivative": "Derivative works (citing the most papers of the graph)",
        "by": "cited by {n} papers of the graph", "citing": "cites {n} papers of the graph",
        "selection": "Selection with abstracts",
        "rule": ("{k} papers chosen as follows: importance of a paper = half closeness to the origin paper, half citations "
                 "per year since publication (logarithmic scale), each relative to the maximum in the graph; each theme receives places according to "
                 "its weight (sum of the importance of its papers), at least one per theme, then its most important papers."),
        "checked": ("Every paper with a DOI or an arXiv identifier was compared with its OpenAlex record: strong "
                    "differences (year, number of authors, citations, DOI given to another work) are reported as they "
                    "are (\"OpenAlex difference\"), not corrected; only a DOI that cannot be found or belongs to another "
                    "work is replaced, when OpenAlex confirms another one, and this is said."),
        "unchecked": "Comparison with OpenAlex impossible (service unreachable): no record was checked.",
        "notes": {"citations": "OpenAlex difference: {s2} citations according to Semantic Scholar, {openalex} according to OpenAlex",
                  "year": "OpenAlex difference: year {s2} according to Semantic Scholar, {openalex} according to OpenAlex",
                  "authors": "OpenAlex difference: {s2} authors according to Semantic Scholar, {openalex} according to OpenAlex",
                  "other-work": "doubtful DOI: OpenAlex gives it to \"{title}\"",
                  "invalid": "DOI not found at doi.org",
                  "replaced": "DOI corrected: Semantic Scholar gave {old} ({why}), OpenAlex confirms this one"},
        "why": {"invalid": "not found at doi.org", "other-work": "given to another work by OpenAlex"},
        "pinned": "pinned by the reader", "pins": " The papers pinned by the reader ({n}) are always included.",
        "theme": "theme: {name}", "noabstract": "(abstract not available)", "source": "abstract: {source}",
        "sources": {"library": "library", "arxiv": "arXiv", "s2": "Semantic Scholar",
                    "openalex": "OpenAlex, rebuilt from a word index (formulas may be damaged)"},
    },
}


def _clean(text):
    return " ".join(str(text or "").split())


def importance(nodes, year=None):
    """{id: importance} : moitié proximité, moitié log(1 + citations par an), chacune rapportée au maximum du graphe.
    Âge d'un article : `year` (année de construction du graphe) − sa parution + 1 ; sans année, celui du plus ancien du
    graphe (ses citations ne le font pas passer pour récent)."""
    year = year or time.gmtime().tm_year
    ages = [max(1, year - n["year"] + 1) for n in nodes if n.get("year")]
    oldest = max(ages, default=1)
    def rate(n):
        return math.log1p((n.get("citations") or 0) / (max(1, year - n["year"] + 1) if n.get("year") else oldest))
    top_score = max((n.get("score") or 0 for n in nodes), default=0) or 1
    top_rate = max((rate(n) for n in nodes), default=0) or 1
    return {n["id"]: 0.5 * (n.get("score") or 0) / top_score + 0.5 * rate(n) / top_rate for n in nodes}


def select(nodes, themes, theme_of, count, year=None, pinned=()):
    """Articles avec résumé (ids, dans l'ordre du graphe). `themes` : thèmes affichés ({others}…), `theme_of` : {id:
    rang du thème}. Un article sans thème (graphe d'un seul domaine) compte comme d'un même groupe. `pinned` :
    articles épinglés par le lecteur, toujours inclus (en tête de leur thème, dont ils prennent les places ; s'ils sont
    plus nombreux que `count`, la sélection les prend tous)."""
    weight = importance(nodes, year)
    pinned = {i for i in pinned if i in weight}
    groups = {}
    for n in nodes:
        groups.setdefault(theme_of.get(n["id"]), []).append(n["id"])
    for members in groups.values():
        members.sort(key=lambda i: (i not in pinned, -weight[i]))
    total = {g: sum(weight[i] for i in members) for g, members in groups.items()}
    real = lambda g: g is not None and g < len(themes) and not themes[g].get("others")  # noqa: E731
    seats = {g: sum(1 for i in members if i in pinned) for g, members in groups.items()}
    left = max(0, min(count, len(nodes)) - len(pinned))
    for g in sorted((g for g in groups if real(g) and not seats[g]), key=lambda g: -total[g]):  # une place par vrai thème d'abord
        if left:
            seats[g], left = 1, left - 1
    while left:
        open_ = [g for g in groups if seats[g] < len(groups[g])]
        if not open_:
            break
        best = max(open_, key=lambda g: (total[g] / (seats[g] + 1), real(g)))
        seats[best], left = seats[best] + 1, left - 1
    chosen = {i for g, members in groups.items() for i in members[:seats[g]]}
    return [n["id"] for n in nodes if n["id"] in chosen]


def _from_library(arxiv_ids):
    if not arxiv_ids:
        return {}
    with db.connect() as connection:
        rows = connection.execute(f"SELECT arxiv_id, abstract FROM papers WHERE arxiv_id IN ({','.join('?' * len(arxiv_ids))})",
                                  list(arxiv_ids)).fetchall()
    return {r["arxiv_id"]: _clean(r["abstract"]) for r in rows if _clean(r["abstract"])}


def _from_s2(ids, api_key):
    with httpx.Client(headers=s2.headers(api_key), timeout=30) as client:
        response = with_retry(s2.paced(lambda: client.post(f"{s2.GRAPH}/paper/batch", params={"fields": "abstract"}, json={"ids": ids}),
                                       api_key), retry_on=(429, 503, 504))
        response.raise_for_status()
        answer = response.json()
    return {i: _clean(item.get("abstract")) for i, item in zip(ids, answer if isinstance(answer, list) else []) if isinstance(item, dict)}


def _from_openalex(dois):
    """{doi en minuscules: résumé} d'après OpenAlex (index inversé des mots remis en ordre ; fiches partagées avec le
    contrôle des articles, crosscheck.py)."""
    return {d: crosscheck.abstract_of(work) for d, work in crosscheck.works(dois).items() if work}


def abstracts(papers, api_key=None):
    """{id: (résumé, source)} des articles `papers` ({id, arxivId, doi}) ; ("", None) si aucun n'a été trouvé. Source :
    library, arxiv, s2 ou openalex (texte reconstruit d'un index de mots : formules souvent abîmées, parfois un texte de
    l'éditeur). Le second élément dit si une source était injoignable (les manquants le sont peut-être pour cela)."""
    with _lock:
        found = {p["id"]: _abstracts[p["id"]] for p in papers if p["id"] in _abstracts}
    wanted = [p for p in papers if p["id"] not in found]
    failed = False
    by_arxiv = {p["arxivId"]: p["id"] for p in wanted if p.get("arxivId")}
    for arxiv_id, text in _from_library(list(by_arxiv)).items():
        found[by_arxiv.pop(arxiv_id)] = (text, "library")
    if by_arxiv:
        try:
            for arxiv_id, meta in fetch_latest(list(by_arxiv)).items():
                if arxiv_id in by_arxiv and _clean(meta.abstract):
                    found[by_arxiv[arxiv_id]] = (_clean(meta.abstract), "arxiv")
        except Exception:
            failed = True
    rest = [p["id"] for p in wanted if p["id"] not in found and not p["id"].startswith("arXiv:")]
    if rest:
        try:
            found.update({i: (text, "s2") for i, text in _from_s2(rest, api_key).items() if text})
        except Exception:
            failed = True
    dois = {p["doi"].lower(): p["id"] for p in wanted if p["id"] not in found and p.get("doi")}
    if dois:
        try:
            found.update({dois[d]: (text, "openalex") for d, text in _from_openalex(list(dois)).items() if d in dois and text})
        except Exception:
            failed = True
    if not failed:  # tous demandés : ceux qui manquent n'en ont pas (gardé aussi, pour ne pas redemander)
        found.update({p["id"]: ("", None) for p in papers if p["id"] not in found})
    with _lock:
        _abstracts.update(found)
    return {p["id"]: found.get(p["id"], ("", None)) for p in papers}, failed


def _authors(paper, short=False):
    names = [_clean(a) for a in paper.get("authors") or [] if _clean(a)]
    if not names:
        return "?"
    if short and len(names) > 3:
        return f"{names[0]} et al."
    return ", ".join(names)


def _ids(paper):
    """arXiv et DOI ; sans l'un ni l'autre (livre, article ancien), l'identifiant Semantic Scholar : chaque entrée se
    retrouve."""
    out = []
    if paper.get("arxivId"):
        out.append(f"arXiv:{paper['arxivId']}")
    if paper.get("doi"):
        out.append(f"DOI {paper['doi']}")
    if not out and paper.get("id") and not str(paper["id"]).startswith("arXiv:"):
        out.append(f"S2 {paper['id']}")
    return out


def _quote(text):
    return "> " + text


def markdown(graph, source="ai", language="fr", api_key=None, pinned=()):
    """{text, count, abstracts, missing, failed, flagged} : le graphe (annoté par related.annotate) mis en Markdown.
    `source` : thèmes de l'IA (« ai », s'il y en a) ou automatiques (« auto »), comme la page les montre ; `pinned` :
    articles épinglés par le lecteur (toujours dans la sélection) ; `flagged` : articles signalés par le contrôle."""
    w = TEXT.get(language, TEXT["en"])
    nodes = graph.get("nodes") or []
    origin = graph["origin"]
    ai = source == "ai" and graph.get("aiThemes")
    themes = (graph["aiThemes"]["themes"] if ai else graph.get("themes")) or []
    theme_of = {n["id"]: n.get("aiTheme" if ai else "theme") for n in nodes}
    width = max(2, len(str(len(nodes))))
    key = {n["id"]: f"p{i + 1:0{width}d}" for i, n in enumerate(nodes)}
    by_id = {n["id"]: n for n in nodes}

    def name(th):
        if th.get("others"):
            return w["general"] if th.get("general") else w["others"]
        return th.get("name") or w["around"].format(who=th.get("around") or "?")

    count = min(LARGE if len(nodes) > 40 else SMALL, len(nodes))
    built = str(graph.get("builtAt") or "")[:4]
    pinned = [i for i in pinned if i in by_id]
    chosen = select(nodes, themes, theme_of, count, int(built) if built.isdigit() else None, pinned)
    # l'article d'origine : ses citations sont celles trouvées parmi les candidats (1000 au plus), pas un total à comparer
    listed = [{**origin, "citations": None}, *nodes, *(graph.get("prior") or []), *(graph.get("derivative") or [])]
    checks, unchecked = crosscheck.check(listed)
    texts, failed = abstracts([{**p, "doi": checks[p["id"]]["doi"]} if p["id"] in checks else p
                               for p in (origin, *(by_id[i] for i in chosen))], api_key)  # DOI corrigé : son résumé

    def ids(p):
        return _ids({**p, "doi": checks[p["id"]]["doi"]} if p["id"] in checks else p)

    def notes(p):
        return [w["notes"][x["kind"]].format(**{**{k: _clean(v) if isinstance(v, str) else v for k, v in x.items()},
                                                "why": w["why"].get(x.get("why"), "")}) for x in checks.get(p["id"], {}).get("notes", [])]

    links = {}
    for a, b, strength, *_ in sorted(graph.get("edges") or [], key=lambda e: -(e[2] or 0)):
        if a in key and b in key:
            links.setdefault(a, []).append(b)
            links.setdefault(b, []).append(a)

    def line(n):
        facts = [*ids(n), w["citations"].format(n=n.get("citations") or 0), w["closeness"].format(score=n.get("score") or 0)]
        if n.get("rel") == "ref":
            facts.append(w["cites"])
        elif n.get("rel") == "cite":
            facts.append(w["cited"])
        near = links.get(n["id"], [])[:5]
        if near:
            facts.append(w["linked"].format(keys=", ".join(key[x] for x in near)))
        if n.get("libraryId"):
            facts.append(w["library"])
        facts += notes(n)
        return f"- **[{key[n['id']]}]** {_authors(n, True)} ({n.get('year') or '?'}). *{_clean(n.get('title'))}*. " + " · ".join(facts)

    date = (graph.get("builtAt") or "")[:10]
    kind = w["none"] if not themes else w["ai"].format(model=graph["aiThemes"].get("model") or "?") if ai else w["auto"]
    out = [f"# {w['title'].format(title=_clean(origin.get('title')))}", "",
           w["intro"].format(date=w["built"].format(date=date) if date else "", n=len(nodes), themes=kind)
           + (w["openalexLinks"] if origin.get("s2Unknown") else w["openalexRefs"] if origin.get("refsFrom") == "openalex" else ""), "",
           w["limits"].format(k=len(chosen)), "", w["unchecked"] if unchecked else w["checked"], "",
           f"## {w['origin']}", ""]
    text, source = texts[origin["id"]]
    out += [f"**{_clean(origin.get('title'))}** — {_authors(origin)} ({origin.get('year') or '?'}). "
            + " · ".join([*ids(origin), *([w["source"].format(source=w["sources"][source])] if text else []), *notes(origin)]), ""]
    if text:
        out += [_quote(text), ""]

    if themes:
        out += [f"## {w['themes']}", ""]
        for i, th in enumerate(themes):
            members = [n for n in nodes if theme_of.get(n["id"]) == i]
            if not members:
                continue
            head = [w["count"].format(n=len(members))]
            if th.get("central") in key:
                head.append(w["central"].format(key=key[th["central"]]))
            out += [f"### {i + 1}. {name(th)} ({', '.join(head)})", "", *map(line, members), ""]
        loose = [n for n in nodes if theme_of.get(n["id"]) is None or theme_of[n["id"]] >= len(themes)]
        if loose:
            out += [f"### {w['others']}", "", *map(line, loose), ""]
    else:
        out += [f"## {w['articles']}", "", *map(line, nodes), ""]

    for part, label, how in (("prior", "prior", "by"), ("derivative", "derivative", "citing")):
        items = graph.get(part) or []
        if items:
            out += [f"## {w[label]}", ""]
            for p in items:
                facts = [*ids(p), w["citations"].format(n=p.get("citations") or 0), w[how].format(n=len(p.get("links") or [])), *notes(p)]
                out.append(f"- {_authors(p, True)} ({p.get('year') or '?'}). *{_clean(p.get('title'))}*. " + " · ".join(facts))
            out.append("")

    out += [f"## {w['selection']}", "", w["rule"].format(k=len(chosen)) + (w["pins"].format(n=len(pinned)) if pinned else ""), ""]
    for i in chosen:
        n = by_id[i]
        rank = theme_of.get(i)
        facts = [f"{_authors(n, True)} ({n.get('year') or '?'})", *ids(n)]
        if themes and rank is not None and rank < len(themes):
            facts.append(w["theme"].format(name=name(themes[rank])))
        if i in pinned:
            facts.append(w["pinned"])
        text, source = texts[i]
        if text:
            facts.append(w["source"].format(source=w["sources"][source]))
        out += [f"### [{key[i]}] {_clean(n.get('title'))}", "", " · ".join(facts), "", _quote(text or w["noabstract"]), ""]

    missing = sum(1 for i in chosen if not texts[i][0])
    return {"text": "\n".join(out).rstrip() + "\n", "count": len(nodes), "abstracts": len(chosen) - missing, "missing": missing,
            "failed": failed, "flagged": sum(1 for c in checks.values() if c["notes"]), "unchecked": unchecked}
