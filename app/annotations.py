"""Annotations d'un article : surlignages, notes d'énoncés et de preuves, fiche de lecture, état de lecture."""

import base64
import json
import re
import sqlite3
import uuid

from . import db

KINDS = ("highlight", "block", "general", "bookmark", "note")  # + « proof » : emplacement de preuve indiqué à la main
# marque-page : nom dans `quote` ; cible {"id": paragraphe du HTML} ou {"pdf": {"page", "top"}} (hauteur en points du
# PDF), et "version" : celle de l'article quand il a été posé (une nouvelle version peut le déplacer)
# note libre (sans passage sélectionné) : texte dans `note` ; cible {"id": paragraphe} ou {"pdf": {"page", "top", "left"}}
PROOF_MODES = ("section", "passage", "immediate", "admitted")
COLORS = ("yellow", "green", "blue", "pink")
STATES = ("understood", "review", "verified")
MAX_IMAGE = 4_000_000  # image d'une zone du PDF (PNG)


def png_bytes(value):
    """Image PNG envoyée par la page (base64, ou « data:image/png;base64,… ») ; None si absente. ValueError si ce
    n'est pas un PNG ou s'il est trop gros."""
    if not value:
        return None
    data = value.split(",", 1)[1] if value.startswith("data:") else value
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("bad image")
    if len(raw) > MAX_IMAGE or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("bad image")
    return raw


def zone_of(target):
    """Zone d'une page du PDF ({"pdf": {"page", "rect": [x0, y0, x1, y1]}}, fractions de la page) ou None."""
    pdf = (target or {}).get("pdf") or {}
    return pdf if "rect" in pdf else None


def _check_zone(zone):
    rect = zone.get("rect")
    ok = isinstance(zone.get("page"), int) and zone["page"] >= 1 and isinstance(rect, list) and len(rect) == 4 \
        and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in rect) and rect[0] < rect[2] and rect[1] < rect[3]
    if not ok:
        raise ValueError("bad zone")


def _check_bookmark(target):
    pdf = target.get("pdf")
    if pdf is not None:
        ok = isinstance(pdf, dict) and isinstance(pdf.get("page"), int) and pdf["page"] >= 1 \
            and all(pdf.get(k) is None or isinstance(pdf[k], (int, float)) for k in ("top", "left"))
    else:
        ok = isinstance(target.get("id"), str) and 0 < len(target["id"]) <= 200
    if not ok:
        raise ValueError("bad bookmark")


def image_path(annotation):
    from .library import paper_dir  # (library importe ce module)
    return paper_dir(annotation["paper_id"]) / "zones" / f"{annotation['id']}.png"


def _row(row):
    item = dict(row)
    item["target"] = json.loads(item["target"]) if item["target"] else None
    return item


def list_for(paper_id):
    with db.connect() as connection:
        rows = connection.execute("SELECT * FROM annotations WHERE paper_id = ? ORDER BY id", (paper_id,)).fetchall()
    items = [_row(r) for r in rows]
    for item in items:
        if zone_of(item["target"]):
            item["image"] = image_path(item).exists()
    return items


def get(annotation_id):
    with db.connect() as connection:
        row = connection.execute("SELECT * FROM annotations WHERE id = ?", (annotation_id,)).fetchone()
    return _row(row) if row else None


AUTHORS = (None, "claude", "codex", "gemini", "local")  # annotation proposée par l'IA, acceptée


RESTORED_UID = re.compile(r"[0-9a-f]{32}")
CREATED_AT = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")


def create(paper_id, kind, target=None, color=None, quote=None, note=None, state=None, author=None, image=None,
           uid=None, created_at=None):
    """Nouvelle annotation ; pour un énoncé, une preuve ou la fiche de lecture, met à jour l'existante. `image` (PNG) :
    celle d'une zone du PDF, montrée dans l'onglet Notes. `uid`, `created_at` : annotation supprimée puis remise
    (« Annuler ») — elle garde son identité (synchronisation, notes à replacer d'un fichier TeX) et sa place."""
    if kind not in KINDS or (color and color not in COLORS) or (state and state not in STATES):
        raise ValueError("bad annotation")
    if zone_of(target):
        _check_zone(zone_of(target))
    elif image:
        raise ValueError("image without zone")
    if author not in AUTHORS:
        raise ValueError("bad author")
    if kind != "highlight":
        author = None  # notes d'énoncé et fiche de lecture : ce sont les vôtres, même complétées par Claude
    if kind == "block" and not (target or {}).get("id"):
        raise ValueError("block without target")  # sinon une nouvelle ligne à chaque enregistrement
    if kind in ("bookmark", "note"):
        _check_bookmark(target or {})
    for attempt in (1, 2):  # (deuxième tour : une requête simultanée vient de créer la ligne unique de l'énoncé)
        try:
            with db.connect() as connection:
                existing = None
                if kind == "general":
                    existing = connection.execute(
                        "SELECT id FROM annotations WHERE paper_id = ? AND kind = 'general'", (paper_id,)).fetchone()
                elif kind == "block":
                    existing = connection.execute(
                        "SELECT id FROM annotations WHERE paper_id = ? AND kind = 'block' AND json_extract(target, '$.id') = ?",
                        (paper_id, (target or {}).get("id"))).fetchone()
                if not existing:
                    if not (uid and RESTORED_UID.fullmatch(uid)
                            and not connection.execute("SELECT 1 FROM annotations WHERE uid = ?", (uid,)).fetchone()):
                        uid = uuid.uuid4().hex
                    cursor = connection.execute(
                        "INSERT INTO annotations (paper_id, kind, target, color, quote, note, state, author, uid, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, datetime('now')))",
                        (paper_id, kind, json.dumps(target) if target else None, color, quote, note, state, author, uid,
                         created_at if created_at and CREATED_AT.fullmatch(created_at) else None))
                    created = cursor.lastrowid
                    connection.execute("DELETE FROM annotation_deletions WHERE uid = ?", (uid,))  # remise : plus supprimée
            break
        except sqlite3.IntegrityError:
            if attempt == 2:
                raise
    if not existing:
        item = get(created)  # relu après l'enregistrement (fin du bloc « with »)
        if image:
            from .library import write_atomic_bytes
            path = image_path(item)
            path.parent.mkdir(parents=True, exist_ok=True)
            write_atomic_bytes(path, image)
            item["image"] = True
        return item
    return update(existing["id"], color=color, note=note, state=state)


def update(annotation_id, color=None, note=None, state=None, clear_state=False, quote=None, version=None, span=None):
    fields = {}
    if span is not None:  # passage surligné du PDF retrouvé ailleurs (document recompilé) : sa nouvelle place
        keys = ("page", "start", "endPage", "end")
        if set(span) != set(keys) or not all(isinstance(span[k], int) and not isinstance(span[k], bool) and 0 <= span[k] < 10_000_000 for k in keys):
            raise ValueError("bad span")
        with db.connect() as connection:
            connection.execute("UPDATE annotations SET target = json_set(target, '$.pdf', json(?)), updated_at = datetime('now') "
                               "WHERE id = ? AND kind = 'highlight' AND json_extract(target, '$.pdf.rect') IS NULL",
                               (json.dumps({k: span[k] for k in keys}), annotation_id))
    if version is not None:  # marque-page vérifié sur la version actuelle de l'article
        with db.connect() as connection:
            connection.execute("UPDATE annotations SET target = json_set(target, '$.version', ?) WHERE id = ? AND kind = 'bookmark'",
                               (int(version), annotation_id))
    if quote is not None:  # nom d'un marque-page
        fields["quote"] = quote
    if color is not None:
        if color not in COLORS:
            raise ValueError("bad color")
        fields["color"] = color
    if note is not None:
        fields["note"] = note
    if state is not None or clear_state:
        if state and state not in STATES:
            raise ValueError("bad state")
        fields["state"] = state or None
    if fields:
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with db.connect() as connection:
            connection.execute(f"UPDATE annotations SET {assignments}, updated_at = datetime('now') WHERE id = ?",
                               (*fields.values(), annotation_id))
    return get(annotation_id)


def _forget(connection, annotation_id):
    """Supprime la ligne et en garde la trace (uid, date) : l'export la porte, l'import d'un autre ordinateur ne la
    ressuscite pas. Les traces de plus d'un an sont oubliées."""
    row = connection.execute("SELECT uid, paper_id FROM annotations WHERE id = ?", (annotation_id,)).fetchone()
    if row and row["uid"]:
        connection.execute("INSERT OR REPLACE INTO annotation_deletions (uid, paper_id, deleted_at) "
                           "VALUES (?, ?, datetime('now'))", (row["uid"], row["paper_id"]))
    connection.execute("DELETE FROM annotation_deletions WHERE deleted_at < datetime('now', '-400 days')")
    connection.execute("DELETE FROM annotations WHERE id = ?", (annotation_id,))


def delete(annotation_id):
    item = get(annotation_id)
    if item and zone_of(item["target"]):
        image_path(item).unlink(missing_ok=True)
    with db.connect() as connection:
        _forget(connection, annotation_id)


def delete_for(paper_id):
    """Article retiré de la bibliothèque : ses notes partent avec lui, sans trace (ce n'est pas une suppression de notes
    à propager)."""
    with db.connect() as connection:
        connection.execute("DELETE FROM annotations WHERE paper_id = ?", (paper_id,))
        connection.execute("DELETE FROM annotation_deletions WHERE paper_id = ?", (paper_id,))


def deletions_for(paper_id):
    """Notes supprimées de cet article, pour l'export : [{"uid", "deleted_at"}]."""
    with db.connect() as connection:
        rows = connection.execute("SELECT uid, deleted_at FROM annotation_deletions WHERE paper_id = ? ORDER BY uid",
                                  (paper_id,)).fetchall()
    return [dict(r) for r in rows]


def papers_with_deletions():
    with db.connect() as connection:
        return {r["paper_id"] for r in connection.execute("SELECT DISTINCT paper_id FROM annotation_deletions")}


def annotated_papers():
    with db.connect() as connection:
        return {r["paper_id"] for r in connection.execute("SELECT DISTINCT paper_id FROM annotations")}


# ---- Emplacement de preuve indiqué à la main (remplace la détection automatique pour cet énoncé)

def _proof_row(connection, paper_id, node_id):
    return connection.execute(
        "SELECT id FROM annotations WHERE paper_id = ? AND kind = 'proof' AND json_extract(target, '$.id') = ?",
        (paper_id, node_id)).fetchone()


def set_proof(paper_id, node_id, mode, ref=None, start=None, end=None):
    if mode not in PROOF_MODES or (mode == "section" and not ref) or (mode == "passage" and not start):
        raise ValueError("bad proof location")
    target = {"id": node_id, "mode": mode}
    if mode == "section":
        target["ref"] = ref
    if mode == "passage":
        target.update(start=start, end=end or start)
    for attempt in (1, 2):  # (deuxième tour : une requête simultanée vient de créer la ligne)
        try:
            with db.connect() as connection:
                existing = _proof_row(connection, paper_id, node_id)
                if existing:
                    connection.execute("UPDATE annotations SET target = ?, updated_at = datetime('now') WHERE id = ?",
                                       (json.dumps(target), existing["id"]))
                else:
                    connection.execute("INSERT INTO annotations (paper_id, kind, target, uid) VALUES (?, 'proof', ?, ?)",
                                       (paper_id, json.dumps(target), uuid.uuid4().hex))
            break
        except sqlite3.IntegrityError:
            if attempt == 2:
                raise


def clear_proof(paper_id, node_id):
    with db.connect() as connection:
        row = _proof_row(connection, paper_id, node_id)
        if row:
            _forget(connection, row["id"])


def proof_overrides(paper_id):
    with db.connect() as connection:
        rows = connection.execute("SELECT target FROM annotations WHERE paper_id = ? AND kind = 'proof'", (paper_id,)).fetchall()
    return {t["id"]: t for t in (json.loads(r["target"]) for r in rows)}


def counts():
    """Par article : nombre d'annotations (un emplacement de preuve indiqué à la main n'en est pas une)."""
    with db.connect() as connection:
        return {r["paper_id"]: r["n"] for r in connection.execute(
            "SELECT paper_id, COUNT(*) AS n FROM annotations WHERE kind != 'proof' GROUP BY paper_id")}


SIDE_KINDS = ("remark", "example", "notation")  # pas comptés dans l'avancement (comme l'onglet Notes)


def stats():
    """Par article : passages surlignés, notes écrites, énoncés compris ou vérifiés (cartes de la bibliothèque)."""
    from . import crossrefs
    with db.connect() as connection:
        rows = connection.execute(
            "SELECT paper_id, SUM(kind = 'highlight') AS highlights, "
            "SUM(note IS NOT NULL AND TRIM(note) != '') AS notes FROM annotations GROUP BY paper_id").fetchall()
        states = connection.execute(
            "SELECT paper_id, json_extract(target, '$.id') AS node FROM annotations "
            "WHERE kind = 'block' AND state IN ('understood', 'verified')").fetchall()
    # comme la barre de l'onglet Notes : énoncés (ni remarque, ni exemple, ni notation) qui existent encore
    done, kinds = {}, {}
    for row in states:
        if row["paper_id"] not in kinds:
            kinds[row["paper_id"]] = {n["id"]: n["kind"] for n in crossrefs.nodes_of(row["paper_id"]) or []}
        kind = kinds[row["paper_id"]].get(row["node"])
        if kind is not None and kind not in SIDE_KINDS:
            done[row["paper_id"]] = done.get(row["paper_id"], 0) + 1
    return {r["paper_id"]: {"highlights": r["highlights"], "notes": r["notes"], "done": done.get(r["paper_id"], 0)} for r in rows}


# ---- Import (notes exportées par arXivReader, bloc de données signé : notesync.py) ----

def _imported_values(item):
    """Annotation importée nettoyée : (genre, cible, valeurs à écrire), ou None si elle est inutilisable."""
    kind = item.get("kind")
    target = item.get("target") if isinstance(item.get("target"), dict) else None
    if kind not in KINDS + ("proof",) or not isinstance(item.get("uid"), str) or not 8 <= len(item["uid"]) <= 64:
        return None
    if kind in ("proof", "block") and not isinstance((target or {}).get("id"), str):
        return None  # (anciennes notes d'énoncé sans cible : rien à quoi les rattacher)
    if not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", str(item.get("updated_at") or "")):
        return None  # date au format de la base, sinon une entrée pourrait l'emporter sur toutes les suivantes
    try:
        if zone_of(target):
            _check_zone(zone_of(target))
        if kind in ("bookmark", "note"):
            _check_bookmark(target or {})
    except ValueError:
        return None
    clean = lambda value, size: value[:size] if isinstance(value, str) else None  # noqa: E731
    return kind, target, {"target": json.dumps(target) if target else None,
                          "color": item.get("color") if item.get("color") in COLORS else None,
                          "quote": clean(item.get("quote"), 5000), "note": clean(item.get("note"), 100000),
                          "state": item.get("state") if item.get("state") in STATES else None,
                          "author": item.get("author") if item.get("author") in AUTHORS else None,
                          "updated_at": clean(item.get("updated_at"), 30) or "1970-01-01 00:00:00"}


def _local_match(connection, paper_id, uid, kind, target):
    """Ligne d'ici que l'annotation importée remplacerait : même identifiant, sinon (fiche, énoncé, preuve) la ligne
    unique de la même cible, même écrite ici indépendamment."""
    existing = connection.execute("SELECT * FROM annotations WHERE uid = ?", (uid,)).fetchone()
    if existing:
        return existing
    if kind == "general":
        return connection.execute("SELECT * FROM annotations WHERE paper_id = ? AND kind = 'general'", (paper_id,)).fetchone()
    if kind in ("block", "proof"):
        return connection.execute(
            "SELECT * FROM annotations WHERE paper_id = ? AND kind = ? AND json_extract(target, '$.id') = ?",
            (paper_id, kind, target["id"])).fetchone()
    return None


def would_replace(paper_id, item):
    """Vrai si l'importer remplacerait une note écrite ici à part (autre identifiant, plus ancienne, autre contenu) :
    sa version d'ici serait perdue. Même identifiant plus ancien = la même note modifiée ailleurs : synchronisation
    normale. Ne touche à rien."""
    prepared = _imported_values(item)
    if not prepared:
        return False
    kind, target, values = prepared
    with db.connect() as connection:
        existing = _local_match(connection, paper_id, item["uid"], kind, target)
    if not existing or existing["paper_id"] != paper_id or existing["uid"] == item["uid"]:
        return False
    return values["updated_at"] > (existing["updated_at"] or "") and (_target(values["target"]) != _target(existing["target"]) or any(
        (values[key] or "") != (existing[key] or "") for key in ("color", "quote", "note", "state")))


def _target(text):
    """Cible d'une note comparée par son contenu (ordre des clés et espaces du JSON indifférents)."""
    try:
        return json.loads(text) if text else None
    except ValueError:
        return text


def import_one(paper_id, item):
    """Annotation importée : ajoutée, remplacée si elle est plus récente que la nôtre, sinon laissée. Rapprochement
    par identifiant stable ; énoncé, preuve, fiche de lecture et emplacement de preuve : par leur cible (un seul par
    article). Renvoie "added", "updated" ou "unchanged"."""
    prepared = _imported_values(item)
    if not prepared:
        return "unchanged"
    kind, target, values = prepared
    clean = lambda value, size: value[:size] if isinstance(value, str) else None  # noqa: E731
    with db.connect() as connection:
        existing = _local_match(connection, paper_id, item["uid"], kind, target)
        if existing and existing["uid"] == item["uid"] and existing["paper_id"] != paper_id:
            return "unchanged"  # même identifiant sur un autre article (annotation copiée) : on n'y touche pas
        if existing:
            if values["updated_at"] <= (existing["updated_at"] or ""):
                return "unchanged"
            assignments = ", ".join(f"{k} = ?" for k in values)
            connection.execute(f"UPDATE annotations SET {assignments} WHERE id = ?", (*values.values(), existing["id"]))
            return "updated"
        gone = connection.execute("SELECT deleted_at FROM annotation_deletions WHERE uid = ?", (item["uid"],)).fetchone()
        if gone and values["updated_at"] <= gone["deleted_at"]:
            return "unchanged"  # supprimée ici depuis cette version : elle ne revient pas
        try:
            connection.execute(
                "INSERT INTO annotations (paper_id, kind, uid, created_at, target, color, quote, note, state, author, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (paper_id, kind, item["uid"], clean(item.get("created_at"), 30) or values["updated_at"], *values.values()))
        except sqlite3.IntegrityError:
            return "unchanged"  # (ligne unique de l'énoncé créée entre-temps)
        connection.execute("DELETE FROM annotation_deletions WHERE uid = ?", (item["uid"],))  # refaite depuis : plus supprimée
        return "added"


def paper_of(uid):
    """Article (ou version archivée) qui porte la note d'identifiant `uid` ici, ou None."""
    if not isinstance(uid, str):
        return None
    with db.connect() as connection:
        row = connection.execute("SELECT paper_id FROM annotations WHERE uid = ?", (uid,)).fetchone()
    return row["paper_id"] if row else None


def _article(connection, paper_id):
    """Article principal d'un identifiant (une version archivée est le même article)."""
    row = connection.execute("SELECT archived_of FROM papers WHERE id = ?", (paper_id,)).fetchone()
    return (row and row["archived_of"]) or paper_id


def import_deletion(paper_id, uid, deleted_at):
    """Suppression venue d'un autre ordinateur : la note d'ici est supprimée si elle n'a pas été modifiée depuis
    (la plus récente l'emporte) ; la trace est gardée pour les imports suivants. Renvoie "deleted" ou "unchanged"."""
    if not (isinstance(uid, str) and 8 <= len(uid) <= 64 and isinstance(deleted_at, str) and CREATED_AT.fullmatch(deleted_at)):
        return "unchanged"
    with db.connect() as connection:
        row = connection.execute("SELECT id, paper_id, updated_at, target FROM annotations WHERE uid = ?", (uid,)).fetchone()
        # la note peut être ici sur une version archivée (mise à jour faite après sa suppression ailleurs)
        if row and (_article(connection, row["paper_id"]) != _article(connection, paper_id) or (row["updated_at"] or "") > deleted_at):
            return "unchanged"  # modifiée après sa suppression ailleurs (ou d'un autre article) : elle reste
        if row:
            target = json.loads(row["target"]) if row["target"] else None
            if zone_of(target):
                image_path({"paper_id": row["paper_id"], "id": row["id"]}).unlink(missing_ok=True)
            connection.execute("DELETE FROM annotations WHERE id = ?", (row["id"],))
        connection.execute("INSERT INTO annotation_deletions (uid, paper_id, deleted_at) VALUES (?, ?, ?) "
                           "ON CONFLICT(uid) DO UPDATE SET deleted_at = MAX(deleted_at, excluded.deleted_at)",
                           (uid, paper_id, deleted_at))
    return "deleted" if row else "unchanged"


def import_image(paper_id, uid, raw, replace=True):
    """Image d'une zone du PDF venue de l'archive : posée sur l'annotation importée (`replace` faux : seulement si elle
    n'en a pas). Image invalide ou annotation absente : ignorée."""
    data = raw if isinstance(raw, bytes) and len(raw) <= MAX_IMAGE and raw.startswith(b"\x89PNG\r\n\x1a\n") else None
    with db.connect() as connection:
        row = connection.execute("SELECT id, paper_id, target FROM annotations WHERE uid = ?", (uid,)).fetchone()
    if not data or not row or row["paper_id"] != paper_id or not zone_of(json.loads(row["target"] or "null")):
        return False
    path = image_path(row)
    if path.exists() and not replace:
        return False
    from .library import write_atomic_bytes
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic_bytes(path, data)
    return True
