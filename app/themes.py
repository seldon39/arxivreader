"""Thèmes des papiers liés : les articles du graphe regroupés en quelques grappes, d'après les liens déjà gardés
(aucune requête en plus), et nommés par les mots de leurs titres qui les distinguent des autres grappes.

Grappes : maximisation de la modularité (méthode de Louvain), résolution choisie pour viser environ un thème pour
8 articles (3 à 6) ; une grappe de moins de 3 articles rejoint sa voisine la plus liée ; une de plus de 15 est
redécoupée si le total reste de 6 au plus ; un article sans grappe rejoint celle dont les titres ressemblent le
plus aux siens (sinon « Autres »). Tout est déterministe : le même graphe donne toujours les mêmes thèmes.
Quelques millisecondes pour 40 articles."""

import math
import re
from collections import Counter, defaultdict

MIN_SIZE, MAX_SIZE, MAX_THEMES = 3, 15, 6
GAMMAS = [0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.15, 1.3, 1.5, 1.75, 2.0, 2.4, 2.9, 3.5]
SPLIT_GAMMAS = [1.0, 1.3, 1.6, 2.0, 2.5, 3.0, 4.0]
ATTACH = 0.12  # ressemblance des titres (cosinus) en deçà de laquelle un article isolé reste dans « Autres »

STOP = set("""a about above after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her here
hers him his how i if in into is it its itself just me more most my no nor not now of off on once only or other our out
over own same she should so some such than that the their them then there these they this those through to too under
until up upon us very was we were what when where which while who whom why will with within without would you your via
using use used new note notes remarks remark approach approaches theory theorems theorem results result study studies
introduction case general generalized two one toward towards""".split())
KEEP_SHORT = {"gl", "cr", "pde", "spin", "lie"}
GENERIC = """manifold kernel complex model space operator problem function equation method property analysis structure
formula estimate bound application applications class type form large small number"""


def stem(word):
    for suffix, replacement in (("ies", "y"), ("sses", "ss"), ("ses", "se"), ("s", "")):
        if word.endswith(suffix) and len(word) > len(suffix) + 2:
            if suffix == "s" and word.endswith(("ss", "us", "is")):
                return word
            return word[:-len(suffix)] + replacement
    return word


GENERIC = {stem(w) for w in GENERIC.split()}


def _words(title, dashes="-"):
    """Mots du titre, formules ôtées ; un mot composé (avec `dashes`) compte pour un."""
    plain = re.sub(r"[\\{}^_]", " ", re.sub(r"\$[^$]*\$", " ", title or "")).replace("’", "'")
    return re.findall(rf"[^\W\d_]+(?:[{dashes}][^\W\d_]+)*", plain)


def terms(title):
    """Clés (radicaux) des mots et paires de mots qui comptent dans un titre."""
    keys = [stem(w) if w not in STOP and (len(w) > 2 or w in KEEP_SHORT) else None for w in map(str.lower, _words(title))]
    # dans l'ordre du titre (un ensemble changerait d'ordre d'un lancement à l'autre, et les noms avec lui)
    return list(dict.fromkeys([k for k in keys if k] + [f"{a} {b}" for a, b in zip(keys, keys[1:]) if a and b]))


# ---------- grappes ----------
def _level(adj, degree, total, gamma, order):
    """Une passe de Louvain : chaque nœud rejoint la communauté voisine qui augmente le plus la modularité."""
    community = {u: i for i, u in enumerate(order)}
    tot = {community[u]: degree[u] for u in order}
    moved, improved = True, False
    while moved:
        moved = False
        for u in order:
            here = community[u]
            links = defaultdict(float)
            for v, w in adj[u].items():
                if v != u:
                    links[community[v]] += w
            tot[here] -= degree[u]
            best, gain = here, links.get(here, 0.0) - gamma * tot[here] * degree[u] / total
            for c in sorted(links):
                g = links[c] - gamma * tot[c] * degree[u] / total
                if g > gain + 1e-12:
                    best, gain = c, g
            tot[best] += degree[u]
            if best != here:
                community[u], moved, improved = best, True, True
    return community, improved


def louvain(ids, weights, gamma):
    """{id: communauté} ; `weights` : {(a, b): poids}."""
    adj = {u: defaultdict(float) for u in ids}
    for (a, b), w in weights.items():
        adj[a][b] += w
        adj[b][a] += w
    total = sum(sum(n.values()) for n in adj.values()) or 1.0
    members, nodes = {u: [u] for u in ids}, list(ids)
    while True:
        degree = {u: sum(adj[u].values()) for u in nodes}
        community, improved = _level(adj, degree, total, gamma, nodes)
        if not improved:
            break
        groups = defaultdict(list)
        for u in nodes:
            groups[community[u]].append(u)
        new = {u: min(g) for g in groups.values() for u in g}  # renommées par leur plus petit membre : déterministe
        merged, grouped = {new[u]: defaultdict(float) for u in nodes}, defaultdict(list)
        for u in nodes:
            grouped[new[u]] += members[u]
            for v, w in adj[u].items():
                merged[new[u]][new[v]] += w
        adj, members, nodes = merged, dict(grouped), sorted(grouped)
        if len(nodes) == 1:
            break
    return {x: i for i, u in enumerate(nodes) for x in members[u]}


def _merge_small(ids, weights, part):
    """Grappes de moins de MIN_SIZE articles : rattachées à la voisine (assez grande) la plus liée, sinon -1."""
    part = dict(part)
    while True:
        size = Counter(part.values())
        small = sorted((c for c in size if c != -1 and size[c] < MIN_SIZE), key=lambda c: (size[c], c))
        if not small:
            return part
        c = small[0]
        link = defaultdict(float)
        for (a, b), w in weights.items():
            if part[a] == c and part[b] != c:
                link[part[b]] += w
            elif part[b] == c and part[a] != c:
                link[part[a]] += w
        options = [(w, -size[o], -o) for o, w in link.items() if o != -1 and size[o] >= MIN_SIZE]
        target = -max(options)[2] if options else -1
        for u in ids:
            if part[u] == c:
                part[u] = target


def _count(part):
    return len({c for c in part.values() if c != -1})


def _choose(ids, weights):
    """Résolution qui donne le nombre de thèmes le plus proche de n/8 (entre 3 et 6), sans « Autres » si possible."""
    target = max(3, min(MAX_THEMES, round(len(ids) / 8)))
    best = None
    for gamma in GAMMAS:
        part = _merge_small(ids, weights, louvain(ids, weights, gamma))
        key = (abs(_count(part) - target), int(-1 in part.values()), gamma)
        if best is None or key < best[0]:
            best = (key, part)
    return best[1]


def _split_big(ids, weights, part):
    """Grappe de plus de MAX_SIZE articles : redécoupée (Louvain plus fin sur elle seule) en parties d'au moins
    MIN_SIZE, si le total reste de MAX_THEMES au plus."""
    following = max(list(part.values()) + [0]) + 1
    changed = True
    while changed:
        changed = False
        size = Counter(part.values())
        for c in sorted(size):
            if c == -1 or size[c] <= MAX_SIZE or _count(part) >= MAX_THEMES:
                continue
            sub = sorted(u for u in ids if part[u] == c)
            inner = {k: w for k, w in weights.items() if part[k[0]] == c and part[k[1]] == c}
            for gamma in SPLIT_GAMMAS:
                split = _merge_small(sub, inner, louvain(sub, inner, gamma))
                pieces = Counter(v for v in split.values() if v != -1)
                if len(pieces) >= 2 and min(pieces.values()) >= MIN_SIZE and _count(part) - 1 + len(pieces) <= MAX_THEMES:
                    order = sorted(pieces, key=lambda v: min(u for u in sub if split[u] == v))
                    renamed = {order[0]: c}
                    for v in order[1:]:
                        renamed[v], following = following, following + 1
                    for u in sub:
                        part[u] = renamed.get(split[u], c)
                    changed = True
                    break
            if changed:
                break
    return part


def _cosine(a, b):
    den = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return sum(a[k] * b.get(k, 0) for k in a) / den if den else 0.0


def _attach(ids, titles, part):
    """Articles sans grappe : rattachés à celle dont les titres ressemblent le plus aux leurs (au-delà de ATTACH)."""
    groups = defaultdict(list)
    for u in ids:
        if part[u] != -1:
            groups[part[u]].append(u)
    if not groups:
        return part
    centers = {c: Counter(k for u in m for k in terms(titles[u])) for c, m in groups.items()}
    for u in ids:
        if part[u] == -1:
            mine = Counter(terms(titles[u]))
            best = max(sorted(centers), key=lambda c: _cosine(mine, centers[c]))
            if _cosine(mine, centers[best]) >= ATTACH:
                part[u] = best
    return part


# ---------- noms ----------
def _surfaces(titles):
    """Forme affichée la plus fréquente de chaque clé (majuscules et accents d'origine)."""
    forms = defaultdict(Counter)
    for title in titles:
        raw = _words(title, "-–")
        low = [w.lower() for w in raw]
        for i, w in enumerate(low):
            forms[stem(w)][raw[i]] += 1
            if i + 1 < len(low):
                forms[f"{stem(w)} {stem(low[i + 1])}"][f"{raw[i]} {raw[i + 1]}"] += 1
    return {k: c.most_common(1)[0][0] for k, c in forms.items()}


def _names(clusters, titles):
    """Un à deux termes par grappe (quatre mots au plus) : fréquents dans ses titres, rares dans les autres ; un mot
    déjà pris par une grappe plus grande passe en dernier. None si rien ne la distingue."""
    shown = _surfaces(titles.values())
    counts = {c: Counter(k for u in m for k in terms(titles[u])) for c, m in clusters.items()}
    names, used = {}, set()
    for c in sorted(clusters, key=lambda c: (-len(clusters[c]), min(clusters[c]))):
        n = len(clusters[c])
        rest = sum(len(m) for o, m in clusters.items() if o != c) or 1
        scored = []
        for key, f in counts[c].items():
            if (f < 2 and n >= 4) or all(w in GENERIC for w in key.split()):
                continue
            share, elsewhere = f / n, sum(counts[o].get(key, 0) for o in counts if o != c) / rest
            if elsewhere >= share:
                continue
            scored.append((-(share * math.log((share + .01) / (elsewhere + .01) + 1) * (1.35 if " " in key else 1)), key))
        taken = {w for k in used for w in k.split()}
        picked = []
        for _, key in sorted(scored, key=lambda s: (bool(set(s[1].split()) & taken), s[0])):
            if key in used or any(set(key.split()) & set(p.split()) for p in picked):
                continue
            picked.append(key)
            if len(picked) == 2 or sum(len(p.split()) for p in picked) >= 4:
                break
        used.update(picked)
        name = ", ".join(shown.get(k, k) for k in picked)
        names[c] = name[:1].upper() + name[1:] if name else None
    return names


def _central(members, weights):
    degree = Counter()
    for (a, b), w in weights.items():
        if a in members and b in members:
            degree[a] += w
            degree[b] += w
    return max(sorted(members), key=lambda u: degree[u])


def themes(nodes, edges):
    """[{name, count, central, around, others}] dans l'ordre d'affichage (les plus grands d'abord, « Autres » en
    dernier) et {id d'article: rang du thème}. `name` vaut None quand aucun mot ne distingue la grappe : la page
    écrit alors « Autour de » l'article central (`around` : premier auteur et année)."""
    titles = {n["id"]: n.get("title") or "" for n in nodes}
    ids = sorted(titles)
    if len(ids) < 2 * MIN_SIZE:
        return [], {}
    weights = {}
    for a, b, strength, *_ in edges:
        if a in titles and b in titles and a != b and strength > 0:
            key = (a, b) if a < b else (b, a)
            weights[key] = weights.get(key, 0) + strength
    part = _attach(ids, titles, _split_big(ids, weights, _choose(ids, weights)))
    clusters = defaultdict(list)
    for u in ids:
        clusters[part[u]].append(u)
    others = clusters.pop(-1, [])
    if len(clusters) < 2:
        return [], {}  # un seul thème : rien à distinguer
    names = _names(clusters, titles)
    by_id = {n["id"]: n for n in nodes}
    found, rank = [], {}
    for c in sorted(clusters, key=lambda c: (-len(clusters[c]), min(clusters[c]))):
        center = by_id[_central(set(clusters[c]), weights)]
        surname = ((center.get("authors") or ["?"])[0].split() or ["?"])[-1]
        found.append({"name": names[c], "count": len(clusters[c]), "central": center["id"],
                      "around": f"{surname} {center.get('year') or ''}".strip(), "others": False})
        rank.update({u: len(found) - 1 for u in clusters[c]})
    if others:
        found.append({"name": None, "count": len(others), "central": None, "around": None, "others": True})
        rank.update({u: len(found) - 1 for u in others})
    return found, rank
