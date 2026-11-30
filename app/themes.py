"""Thèmes des papiers liés : les articles du graphe regroupés par domaine de recherche, d'après les liens déjà gardés
(aucune requête en plus), et nommés par des groupes de mots de leurs titres. Sans réseau ni IA, déterministe (le
même graphe donne toujours les mêmes thèmes, quel que soit PYTHONHASHSEED) ; quelques millisecondes pour 100 articles.

Le nombre de thèmes vient de la structure du graphe, pas d'une cible : un champ homogène (tous les articles sur les
noyaux de Bergman, par exemple) reste UN thème, et `themes` rend alors ([], {}) (la page retombe sur les couleurs
par année). Étapes :
1. les articles presque sans lien (force totale d'au plus 10 % de la médiane : références de fond, manuels, articles
   d'un autre domaine cités par le seul article d'origine) sont mis de côté ;
2. Louvain (modularité, résolution 1) sur les autres donne des grappes ; celles de moins de 3 articles sont mises de
   côté aussi ;
3. des grappes sont fusionnées tant que deux d'entre elles se ressemblent trop : R(A, B) = liens(A, B) /
   racine(liens(A, A) · liens(B, B)) au moins égal à MERGE (les liens entre elles pèsent autant que ceux de chacune) ;
4. un article mis de côté rejoint une grappe par ses liens (au moins deux liens minimaux vers elle) ou par la
   ressemblance de son titre avec les siens ; sinon il va dans « Autres » (le fond du graphe) ;
5. au plus MAX_THEMES thèmes (les couleurs de la page) : les grappes plus petites vont dans « Autres » ;
6. moins de deux thèmes au final : ([], {}).
Les noms sont des groupes de mots contigus des titres (jusqu'à 4 mots), pas des mots épars."""

import math
import re
from collections import Counter, defaultdict

MIN_SIZE = 3    # une grappe de moins de 3 articles n'est pas un thème
GAMMA = 1.0     # résolution de Louvain : la modularité usuelle, sans cible de nombre de thèmes
MERGE = 0.8     # R(A, B) à partir duquel deux grappes ne font qu'un thème
WEAK = 0.1      # un article dont la force totale est au plus WEAK × la médiane est « presque sans lien »
LINK_MIN = 6    # force de liens vers une grappe (deux liens minimaux de 3) qui suffit à y rattacher un article
ATTACH = 0.15   # ressemblance des titres (cosinus) qui suffit à rattacher un article
PHRASE = 4      # mots (hors « of ») au plus dans un groupe de mots d'un nom
NAME_WORDS = 5  # mots au plus dans un nom (un ou deux groupes)
MAX_THEMES = 6  # couleurs distinctes de la page (--theme-0…5) : les grappes plus petites vont dans « Autres »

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
# Un groupe de mots d'un nom ne finit pas sur un adjectif (« Maryland model, sharp », « Quantum Hall, integer »).
# Fins de mots qui marquent presque toujours un adjectif, avec leurs exceptions (noms) ; adjectifs sans ces fins.
ADJ_ENDINGS = ("al", "ic", "ive", "ous", "ary", "ian", "ible", "able", "ful", "less", "ed")
NOUNS = set("""integral potential interval metric logic topic fractal signal journal material hamiltonian lagrangian
laplacian field model need speed seed bed""".split())
ADJECTIVES = set("""random quantum integer sharp free large small new exact optimal local global discrete continuous finite
infinite stable linear nonlinear smooth strong weak high low simple multiple double compact open closed positive
negative real complex generic formal rigid classical semiclassical asymptotic sharp""".split())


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


def _merge(cores, weights):
    """Fusionne les grappes (dict {nom: ensemble d'articles}) tant que R(A, B) >= MERGE ; plus forte ressemblance d'abord."""
    owner = {u: c for c, m in cores.items() for u in m}
    inner, cross = Counter(), Counter()
    for (a, b), w in weights.items():
        if a in owner and b in owner:
            if owner[a] == owner[b]:
                inner[owner[a]] += w
            else:
                cross[tuple(sorted((owner[a], owner[b])))] += w
    while cross:
        score, c, d = max((w / math.sqrt(max(inner[c], 1) * max(inner[d], 1)), -c, -d) for (c, d), w in cross.items())
        if score < MERGE:
            break
        c, d = -c, -d  # (c < d, grâce au signe : à score égal, la plus petite paire d'abord)
        cores[c] |= cores.pop(d)
        inner[c] += inner.pop(d, 0) + cross.pop((c, d))
        for (a, b), w in list(cross.items()):
            if d in (a, b):
                del cross[(a, b)]
                other = a if b == d else b
                cross[tuple(sorted((c, other)))] += w
    return cores


def _vectors(clusters, titles):
    return {c: Counter(k for u in m for k in terms(titles[u])) for c, m in clusters.items()}


def partition(ids, titles, weights):
    """{id: numéro de thème, ou -1 pour « Autres »} (voir l'en-tête du module pour la méthode)."""
    strength = Counter()
    for (a, b), w in weights.items():
        strength[a] += w
        strength[b] += w
    median = sorted(strength[u] for u in ids)[len(ids) // 2]
    weak = {u for u in ids if strength[u] <= WEAK * median}
    kept = [u for u in ids if u not in weak]
    inside = {k: w for k, w in weights.items() if k[0] not in weak and k[1] not in weak}
    found = defaultdict(list)
    for u, c in louvain(kept, inside, GAMMA).items():
        found[c].append(u)
    cores = _merge({c: set(m) for c, m in found.items() if len(m) >= MIN_SIZE}, inside)
    part = {u: -1 for u in ids}
    for c, m in cores.items():
        part.update(dict.fromkeys(m, c))
    centers = _vectors(cores, titles)
    for u in ids:
        if part[u] != -1 or not cores:
            continue
        mine = Counter(terms(titles[u]))
        link = {c: sum(weights.get(tuple(sorted((u, v))), 0) for v in m) for c, m in cores.items()}
        best = max(sorted(cores), key=lambda c: link[c]) if u not in weak else None
        if best is not None and link[best] >= LINK_MIN:
            part[u] = best
            continue
        best = max(sorted(cores), key=lambda c: _cosine(mine, centers[c]))
        if _cosine(mine, centers[best]) >= ATTACH:
            part[u] = best
    return part


def _cosine(a, b):
    den = math.sqrt(sum(v * v for v in a.values()) * sum(v * v for v in b.values()))
    return sum(a[k] * b.get(k, 0) for k in a) / den if den else 0.0


# ---------- noms ----------
def _tokens(title):
    """[(clé, forme affichée)] des mots d'un titre (un mot composé compte pour un)."""
    out = []
    for raw in _words(title, "-–"):
        shown = raw.capitalize() if len(raw) > 3 and raw.isupper() else raw  # « SCALAR » -> « Scalar »
        out.append((stem(raw.lower().replace("–", "-")), shown, raw.lower()))
    return out


def _admissible(words):
    """Un groupe de mots (clés, minuscules) est un nom possible : ni début ni fin sur un mot vide, ni fin sur un
    adjectif, pas seulement des mots génériques, pas d'adverbe ni de chiffre romain à la fin, pas de mot vide à l'intérieur sauf « of »."""
    first, last = words[0], words[-1]
    if first[2] in STOP or last[2] in STOP or last[2] in ADJECTIVES or last[2].endswith("ly"):
        return False
    if any(len(w[2]) < 3 and w[2] not in KEEP_SHORT for w in (first, last)) or re.fullmatch("[ivx]+", last[2]):  # « II »
        return False
    if any(w[2] in STOP and w[2] != "of" for w in words[1:-1]):
        return False
    if last[2] not in NOUNS and not last[2].endswith("s") and last[2].endswith(ADJ_ENDINGS) and len(last[2]) > 4:
        return False
    return not all(w[0] in GENERIC for w in words)


def _phrases(title):
    """{clé du groupe de mots: forme affichée} : tous les groupes de 1 à PHRASE mots contigus admissibles du titre."""
    tokens, found = _tokens(title), {}
    for i in range(len(tokens)):
        for j in range(i + 1, len(tokens) + 1):
            words = tokens[i:j]
            if sum(w[2] != "of" for w in words) > PHRASE:
                break
            if _admissible(words):
                found.setdefault(" ".join(w[0] for w in words), " ".join(w[1] for w in words))
    return found


def _names(clusters, titles):
    """Un à deux groupes de mots par grappe (NAME_WORDS mots au plus en tout), fréquents dans ses titres et rares dans les
    autres, de préférence longs (« Bergman kernel expansion » plutôt que « Bergman ») ; un mot déjà pris par le nom
    d'une grappe plus grande passe en dernier. None si rien ne distingue la grappe."""
    per_title = {u: _phrases(t) for u, t in titles.items()}
    count = {c: Counter(k for u in m for k in per_title[u]) for c, m in clusters.items()}
    everywhere = Counter()
    for counter in count.values():
        everywhere.update(counter)
    shown = defaultdict(Counter)
    for u in sorted(titles):
        for k, v in per_title[u].items():
            shown[k][v] += 1
    names, taken = {}, set()
    total = len(titles)
    for c in sorted(clusters, key=lambda c: (-len(clusters[c]), min(clusters[c]))):
        n = len(clusters[c])
        rest = (total - n) or 1
        scored = []
        for key, f in count[c].items():
            length = sum(w != "of" for w in key.split(" "))
            if f < 2 and (n >= 4 or length > 2):
                continue
            share, elsewhere = f / n, (everywhere[key] - f) / rest
            if elsewhere >= share:
                continue
            # un mot seul est vague (« Phase », « Matrix ») : les groupes de plusieurs mots passent devant
            scored.append((share * math.log((share + .01) / (elsewhere + .01) + 1) * (.6, 1.25, 1.5, 1.6)[length - 1], f, key))
        # un groupe de mots est écarté si un groupe plus long le contient et le suit de près
        keys = {key for _, _, key in scored}
        best_f = {key: f for _, f, key in scored}
        scored = [s for s in scored
                  if not any(s[2] != o and f" {s[2]} " in f" {o} " and best_f[o] >= .7 * s[1] for o in keys)]
        picked, used, top = [], set(), 0
        for score, f, key in sorted(scored, key=lambda s: (bool(set(s[2].split()) & taken), -s[0], s[2])):
            words = {w for w in key.split() if w != "of"}
            if words & used or len(used) + len(words) > NAME_WORDS or (picked and (score < .5 * top or len(words) < 2)):
                continue
            top = top if picked else score
            picked.append(key)
            used |= words
            if len(picked) == 2:
                break
        taken |= used
        name = ", ".join(shown[k].most_common(1)[0][0] for k in picked)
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
    """([{name, count, central, around, others}], {id d'article: rang du thème}) dans l'ordre d'affichage (les plus
    grands d'abord, « Autres » en dernier). `name` vaut None quand aucun groupe de mots ne distingue la grappe : la
    page écrit alors « Autour de » l'article central (`around` : premier auteur et année). Un seul thème (ou
    aucun) : ([], {}), la page colore alors par année."""
    titles = {n["id"]: n.get("title") or "" for n in nodes}
    ids = sorted(titles)
    if len(ids) < 2 * MIN_SIZE:
        return [], {}
    weights = {}
    for a, b, strength, *_ in edges:
        if a in titles and b in titles and a != b and strength > 0:
            key = (a, b) if a < b else (b, a)
            weights[key] = weights.get(key, 0) + strength
    part = partition(ids, titles, weights)
    clusters = defaultdict(list)
    for u in ids:
        clusters[part[u]].append(u)
    others = clusters.pop(-1, [])
    for c in sorted(clusters, key=lambda c: (-len(clusters[c]), min(clusters[c])))[MAX_THEMES:]:
        others += clusters.pop(c)
    others.sort()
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
