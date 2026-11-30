"""Thèmes des papiers liés choisis et nommés par l'assistant IA (en plus de ceux, automatiques, de themes.py).

Une seule demande, faite à l'initiative de l'utilisateur (bouton de la page) : l'assistant reçoit les titres des articles
du graphe (clés courtes p01, p02…, premier auteur, année, citations) et les thèmes automatiques comme simple indice, et
répond en JSON {"themes": [{"name", "papers": [clés]}], "general": [clés]}. La réponse est validée avec tolérance
(texte autour du JSON, clés inconnues, article cité deux fois, articles oubliés) puis gardée pour ce graphe : elle ne
sert qu'au graphe pour lequel elle a été faite (même construction, mêmes articles).

Même forme que themes.themes : ([{name, count, central, around, others, general}], {id d'article: rang}). Les articles
« généraux » et ceux que l'assistant n'a pas classés forment l'entrée finale (`others`, `general`)."""

import asyncio
import json
import re
import time
from collections import defaultdict

from . import ai, db

MAX_THEMES = 6
TIMEOUT = 600   # secondes : au-delà, la demande est abandonnée (assistant bloqué)
WATCH = 1       # secondes entre deux regards sur la page (a-t-elle renoncé ?)
NAME_MAX = 80
SCHEMA = """CREATE TABLE IF NOT EXISTS related_themes (
    arxiv_id TEXT PRIMARY KEY,
    built_at TEXT NOT NULL,
    model TEXT NOT NULL,
    language TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now'))
)"""

CRITERION = """The user's notion of "theme": one theme per genuinely distinct research area as a working mathematician would see it.
If all papers are on the same subject (e.g. everything is Bergman kernels / Toeplitz operators / Berezin-Toeplitz quantization), that is ONE theme — do not split a homogeneous field into artificial sub-themes.
Distinct areas get distinct themes, e.g. extremal/balanced/canonical metrics and K-stability vs Bergman kernel asymptotics; mathematical physics (entanglement entropy, quantum Hall) vs probability (random matrices, Coulomb gases); Anderson localization vs quasi-periodic operators when clearly separate communities.
Background references that do not belong to any theme of the graph (textbooks used as tools, broad reviews, isolated papers from another field cited only by the origin paper, e.g. "Markov chains and mixing times" in a spectral-theory graph) go to "general", not into a fake theme.
Usually 1 to 6 themes. A theme should normally have at least 3 papers."""

SYSTEM = f"""You help a mathematician read the "related papers" graph of a paper: the papers closest to it, found from shared references and co-citations. Your task is to group these papers into themes and to name them.

{CRITERION}

Names: short noun phrases (2 to 6 words) that a specialist would use, written in {{language}}, never a dangling adjective (not "Geometric", but "Geometric quantization").
You only see titles, first authors, years and citation counts; use your knowledge of the field. The automatic themes given below are only a hint: ignore them when they are wrong.

Answer with a single JSON object and nothing else, in this exact form:
{{"themes": [{{"name": "...", "papers": ["p01", "p02"]}}], "general": ["p07"]}}
Each paper key appears at most once, in "themes" or in "general". Use only the keys given."""

LANGUAGES = {"fr": "French", "en": "English"}


class Invalid(ai.AIError):
    """Réponse de l'assistant inutilisable (pas de JSON, aucun thème exploitable)."""

    def __init__(self, message="The assistant's answer has no usable theme"):
        super().__init__(message, "bad-answer")


def _ensure():
    with db.connect() as connection:
        connection.execute(SCHEMA)


def _keys(nodes):
    """Clés courtes (p01…) des articles, dans l'ordre du graphe (les plus proches d'abord)."""
    width = max(2, len(str(len(nodes))))
    return {f"p{i + 1:0{width}d}": n["id"] for i, n in enumerate(nodes)}


def _lookup(keys, key):
    """Article d'une clé de la réponse (« p07 », ou « p7 », « P007 » : seul le numéro compte), ou None."""
    found = re.fullmatch(r"p0*(\d{1,6})", key.strip().lower()) if isinstance(key, str) else None
    return next((pid for k, pid in keys.items() if found and int(k[1:]) == int(found.group(1))), None)


def _clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def build_prompt(graph, language):
    """(consigne, demande) envoyées à l'assistant ; les thèmes automatiques servent d'indice."""
    nodes = graph["nodes"]
    keys = _keys(nodes)
    key_of = {pid: key for key, pid in keys.items()}
    origin = graph["origin"]
    lines = [f"Origin paper: {_clean(origin.get('title'), 250)} — {', '.join(origin.get('authors') or [])[:200] or '?'} ({origin.get('year') or '?'})",
             "", "Papers of the graph (key | first author | year | citations | title):"]
    for n in nodes:
        first = (n.get("authors") or ["?"])[0]
        lines.append(f"{key_of[n['id']]} | {_clean(first, 60)} | {n.get('year') or '?'} | {n.get('citations') or 0} | {_clean(n.get('title'), 220)}")
    hint = graph.get("themes") or []
    if hint:
        lines += ["", "Automatic themes (hint only, from the links between papers):"]
        for i, theme in enumerate(hint):
            members = [key_of[n["id"]] for n in nodes if n.get("theme") == i]
            label = "others" if theme.get("others") else _clean(theme.get("name") or theme.get("around"), 100)
            lines.append(f"- {label}: {', '.join(members)}")
    lines += ["", f"Name the themes in {LANGUAGES.get(language, 'English')}. Answer with the JSON object only."]
    return SYSTEM.replace("{language}", LANGUAGES.get(language, "English")), "\n".join(lines)


def _object(text):
    """Premier objet JSON de la réponse portant une liste « themes » (code entouré de ```, texte avant ou après)."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text or ""):
        try:
            found, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(found, dict) and isinstance(found.get("themes"), list):
            return found
    raise Invalid()


def parse(text, nodes):
    """Réponse de l'assistant → {"themes": [{"name", "papers": [id]}], "general": [id]} (ids d'articles du graphe).
    Clés inconnues ignorées ; un article cité deux fois garde son premier thème ; un nom vide écarte le thème ; deux
    thèmes de même nom n'en font qu'un ; un « thème » d'un seul article rejoint « général » ; au plus 6 thèmes (les
    plus grands) ; ce qui n'est classé nulle part reste dans « général »."""
    keys = _keys(nodes)
    answer = _object(text)
    seen, found = set(), []
    for entry in answer["themes"]:
        name = _clean(entry.get("name"), NAME_MAX) if isinstance(entry, dict) else ""
        if not name or not isinstance(entry.get("papers"), list):
            continue
        papers = []
        for key in entry["papers"]:
            pid = _lookup(keys, key)
            if pid and pid not in seen:
                seen.add(pid)
                papers.append(pid)
        same = next((theme for theme in found if theme["name"].casefold() == name.casefold()), None)
        if same:
            same["papers"] += papers
        elif papers:
            found.append({"name": name, "papers": papers})
    alone = [p for theme in found if len(theme["papers"]) < 2 for p in theme["papers"]]
    found = [theme for theme in found if len(theme["papers"]) >= 2]
    if not found:
        raise Invalid()
    ranked = [found[i] for i in sorted(range(len(found)), key=lambda i: (-len(found[i]["papers"]), i))[:MAX_THEMES]]
    general = list(alone)
    for key in answer.get("general") if isinstance(answer.get("general"), list) else []:
        pid = _lookup(keys, key)
        if pid and pid not in seen:
            seen.add(pid)
            general.append(pid)
    placed = {p for theme in ranked for p in theme["papers"]} | set(general)
    rest = [n["id"] for n in nodes if n["id"] not in placed]  # non classés, et thèmes au-delà du sixième
    return {"themes": ranked, "general": general + rest}


def assemble(groups, nodes, edges):
    """([{name, count, central, around, others, general}], {id: rang}) d'après les groupes validés. `central` : le
    membre le plus lié aux autres du thème (poids des liens), comme pour les thèmes automatiques."""
    by_id = {n["id"]: n for n in nodes}
    weight = defaultdict(float)
    for a, b, strength, *_ in edges:
        weight[a, b] = weight[b, a] = weight[a, b] + (strength or 0)

    def entry(name, members, others):
        center = None
        if not others:
            center = by_id[max(sorted(members), key=lambda u: sum(weight[u, v] for v in members if v != u))]
        surname = ((center.get("authors") or ["?"])[0].split() or ["?"])[-1] if center else None
        return {"name": name, "count": len(members), "central": center["id"] if center else None,
                "around": f"{surname} {center.get('year') or ''}".strip() if center else None, "others": others, "general": others}

    found, rank = [], {}
    for theme in groups["themes"]:
        found.append(entry(theme["name"], theme["papers"], False))
        rank.update({u: len(found) - 1 for u in theme["papers"]})
    if groups["general"]:
        found.append(entry(None, groups["general"], True))
        rank.update({u: len(found) - 1 for u in groups["general"]})
    return found, rank


def save(arxiv_id, built_at, model, language, groups):
    _ensure()
    stored = {"themes": groups["themes"], "general": groups["general"]}
    with db.connect() as connection:
        connection.execute("INSERT INTO related_themes (arxiv_id, built_at, model, language, data, created_at) VALUES (?, ?, ?, ?, ?, datetime('now')) "
                           "ON CONFLICT(arxiv_id) DO UPDATE SET built_at = excluded.built_at, model = excluded.model, "
                           "language = excluded.language, data = excluded.data, created_at = excluded.created_at",
                           (arxiv_id, built_at, model, language, json.dumps(stored, ensure_ascii=False)))


def stored(arxiv_id, graph):
    """Thèmes de l'assistant gardés pour ce graphe : {"themes", "rank", "model", "createdAt", "language"}, ou None
    (rien de gardé, graphe reconstruit depuis, ou articles qui ne correspondent plus)."""
    built = graph.get("builtAt")
    if not built:
        return None
    _ensure()
    with db.connect() as connection:
        row = connection.execute("SELECT built_at, model, language, data, created_at FROM related_themes WHERE arxiv_id = ?", (arxiv_id,)).fetchone()
    if not row or row["built_at"] != built:
        return None
    try:
        groups = json.loads(row["data"])
        ids = {n["id"] for n in graph["nodes"]}
        members = [p for theme in groups["themes"] for p in theme["papers"]] + groups["general"]
        if set(members) != ids or len(members) != len(ids):
            return None
        found, rank = assemble(groups, graph["nodes"], graph["edges"])
    except (ValueError, KeyError, TypeError):
        return None
    return {"themes": found, "rank": rank, "model": row["model"], "createdAt": row["created_at"], "language": row["language"]}


async def generate(arxiv_id, graph, model, language, cancelled=None, current=None):
    """Demande à l'assistant, valide sa réponse et la garde. `cancelled` : coroutine qui dit si la page a renoncé ;
    elle est consultée chaque seconde, même quand l'assistant ne dit encore rien (réflexion, modèle local lent) : la
    demande est alors arrêtée (le programme de l'assistant avec elle) et rien n'est gardé (None). Au-delà de TIMEOUT,
    abandon. `current` : fonction qui rend la date de construction du graphe gardé maintenant ; reconstruit pendant
    la demande, la réponse (faite pour l'ancien) n'est pas gardée (erreur « stale-graph »)."""
    if not graph.get("builtAt") or not graph.get("nodes"):
        raise ai.AIError("No kept graph", "no-graph")
    system, prompt = build_prompt(graph, language)

    async def collect():
        return "".join([text async for text in ai.stream_answer(system, prompt, model)])

    task = asyncio.ensure_future(collect())
    started = time.monotonic()
    try:
        while not (await asyncio.wait({task}, timeout=WATCH))[0]:
            if cancelled is not None and await cancelled():
                return None
            if time.monotonic() - started > TIMEOUT:
                raise ai.AIError("The assistant did not answer in time", "timeout")
        text = task.result()
    finally:
        if not task.done():
            task.cancel()  # ferme le flux : le programme de l'assistant est arrêté (providers._run)
            await asyncio.gather(task, return_exceptions=True)
    if cancelled is not None and await cancelled():
        return None  # réponse arrivée, mais la page a renoncé entre-temps : rien n'est gardé
    if current is not None and await current() != graph["builtAt"]:
        raise ai.AIError("The graph was rebuilt meanwhile", "stale-graph")
    groups = parse(text, graph["nodes"])
    save(arxiv_id, graph["builtAt"], model, language, groups)
    return stored(arxiv_id, graph)
