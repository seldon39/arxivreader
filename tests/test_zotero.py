"""Synchronisation avec Zotero : un faux Zotero en mémoire (API web v3, ce que l'application en utilise)."""

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import db, folders, main, zotero


class Answer:
    def __init__(self, status, body=None, total=None):
        self.status_code = status
        self.body = body
        self.headers = {"Total-Results": str(total)} if total is not None else {}

    def json(self):
        return self.body


class FakeZotero:
    """Bibliothèque Zotero d'un utilisateur : collections et éléments, numéros de version."""

    def __init__(self):
        self.collections = {}  # clé → {key, version, data: {name, parentCollection}}
        self.items = {}        # clé → {key, version, data: {…, collections, deleted?}}
        self.version = 0
        self.serial = 0
        self.requests = []
        self.refuse = set()  # clés dont l'écriture échoue (élément changé entre-temps)
        self.purged = {}     # éléments supprimés définitivement → version de la suppression

    def _key(self):
        self.serial += 1
        return f"K{self.serial:07d}"

    def add_collection(self, name, parent=False):
        self.version += 1
        key = self._key()
        self.collections[key] = {"key": key, "version": self.version, "data": {"key": key, "name": name, "parentCollection": parent}}
        return key

    def add_item(self, data):
        self.version += 1
        key = self._key()
        self.items[key] = {"key": key, "version": self.version, "data": {"key": key, "collections": [], **data}}
        return key

    def request(self, method, url, params=None, json=None, headers=None):
        assert headers["Zotero-API-Key"] == "a" * 24
        path = url.removeprefix(zotero.API)
        self.requests.append((method, path))
        params = params or {}
        if path == "/keys/current":
            return Answer(200, {"userID": 7, "username": "chercheur", "access": {"user": {"library": True, "write": True}}})
        assert path.startswith("/users/7/")
        path = path.removeprefix("/users/7")
        def page(rows):
            answer = Answer(200, rows[int(params.get("start", 0)):int(params.get("start", 0)) + int(params.get("limit", 100))], len(rows))
            answer.headers["Last-Modified-Version"] = str(self.version)
            return answer
        if method == "GET":
            if path == "/collections":
                return page(list(self.collections.values()))
            if m := re.fullmatch(r"/collections/(\w+)/collections", path):
                return page([c for c in self.collections.values() if c["data"]["parentCollection"] == m.group(1)])
            if m := re.fullmatch(r"/collections/(\w+)/items/top", path):
                return page([i for i in self.items.values() if m.group(1) in i["data"]["collections"] and not i["data"].get("deleted")])
            if m := re.fullmatch(r"/collections/(\w+)", path):
                return Answer(200, self.collections[m.group(1)]) if m.group(1) in self.collections else Answer(404)
            if path == "/deleted":
                return Answer(200, {"items": [k for k, v in self.purged.items() if v > int(params.get("since", 0))], "collections": []})
            if path == "/items/top":
                rows = [i for i in self.items.values() if params.get("includeTrashed") or not i["data"].get("deleted")]
                rows = [i for i in rows if i["version"] > int(params.get("since", 0))]
                if "q" in params:  # comme Zotero : titre, auteurs, année (pas l'adresse ni « extra »)
                    rows = [i for i in rows if params["q"].lower() in (i["data"].get("title", "") + str(i["data"].get("creators", ""))).lower()]
                return page(rows)
            if path == "/items" and "itemKey" in params:
                return page([self.items[k] for k in params["itemKey"].split(",") if k in self.items])
            if m := re.fullmatch(r"/items/(\w+)", path):
                return Answer(200, self.items[m.group(1)]) if m.group(1) in self.items else Answer(404)
        if method == "POST" and path in ("/collections", "/items"):
            store = self.collections if path == "/collections" else self.items
            successful, failed = {}, {}
            for index, obj in enumerate(json):
                self.version += 1
                if "key" in obj:  # mise à jour partielle
                    current = store[obj["key"]]
                    if obj["version"] != current["version"] or obj["key"] in self.refuse:
                        failed[str(index)] = {"key": obj["key"], "code": 412, "message": "changed"}
                        continue
                    current["data"].update({k: v for k, v in obj.items() if k not in ("key", "version")})
                    current["version"] = self.version
                    successful[str(index)] = current
                else:
                    key = self._key()
                    store[key] = {"key": key, "version": self.version, "data": {"key": key, **obj}}
                    successful[str(index)] = store[key]
            return Answer(200, {"successful": successful, "failed": failed})
        if method == "PATCH" and (m := re.fullmatch(r"/collections/(\w+)", path)):
            collection = self.collections[m.group(1)]
            if headers.get("If-Unmodified-Since-Version") != str(collection["version"]):
                return Answer(412)
            self.version += 1
            collection["data"].update(json)
            collection["version"] = self.version
            return Answer(204)
        if method == "DELETE" and (m := re.fullmatch(r"/collections/(\w+)", path)):
            self.collections.pop(m.group(1))
            for item in self.items.values():  # comme Zotero : les éléments restent, sortis de la collection
                item["data"]["collections"] = [c for c in item["data"]["collections"] if c != m.group(1)]
            return Answer(204)
        raise AssertionError(f"requête inattendue {method} {path}")

    def close(self):
        pass

    def named(self, name):
        return next(k for k, c in self.collections.items() if c["data"]["name"] == name)


def save(arxiv_id, title, in_library=1):
    db.save_paper({"id": arxiv_id.replace("/", "_"), "arxiv_id": arxiv_id, "title": title, "authors": ["Xiaonan Ma", "George Marinescu"],
                   "abstract": "", "categories": [], "published": "2008-06-14", "in_library": in_library})
    return arxiv_id.replace("/", "_")


class Sync(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.zotero = FakeZotero()
        self.imported = []

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def importer(self, arxiv_id):
        self.imported.append(arxiv_id)
        save(arxiv_id, f"Imported {arxiv_id}")
        return db.get_paper(arxiv_id.replace("/", "_"))

    def run_sync(self):
        return zotero.sync("a" * 24, http=self.zotero, importer=self.importer)

    def places(self, item_key):
        names = {k: c["data"]["name"] for k, c in self.zotero.collections.items()}
        return sorted(names[c] for c in self.zotero.items[item_key]["data"]["collections"])

    def folder_of(self, name):
        return next(f for f in folders.list_folders() if f["name"] == name)

    def test_two_way(self):
        # arXivReader : A (dossier « Toeplitz ») et B ; Zotero : B déjà présent, dans « Thèse », hors arXivReader
        a = save("0806.2370", "Toeplitz operators")
        b = save("math/0404494", "Bergman kernel")
        save("1111.1111", "Seulement lu", in_library=0)
        toeplitz = folders.create("Toeplitz", [a])
        these = self.zotero.add_collection("Thèse")
        b_item = self.zotero.add_item({"itemType": "journalArticle", "title": "On the asymptotic expansion", "url": "https://arxiv.org/abs/math/0404494v3",
                                       "collections": [these]})

        report = self.run_sync()
        self.assertEqual((report["toZotero"], report["fromZotero"]), (2, 0))
        a_item = next(k for k, i in self.zotero.items.items() if i["data"].get("archiveID") == "arXiv:0806.2370")
        self.assertEqual(self.places(a_item), ["Toeplitz", "arXivReader"])
        self.assertEqual(self.places(b_item), ["Thèse", "arXivReader"])  # lié, pas recréé ; « Thèse » gardée
        self.assertEqual(len(self.zotero.items), 2)
        self.assertEqual(self.zotero.items[a_item]["data"]["creators"][0], {"creatorType": "author", "firstName": "Xiaonan", "lastName": "Ma"})

        # rien n'a changé : rien n'est écrit
        writes = len([r for r in self.zotero.requests if r[0] != "GET"])
        self.run_sync()
        self.assertEqual(len([r for r in self.zotero.requests if r[0] != "GET"]), writes)

        # dans Zotero : C rangé dans « Toeplitz », nouvelle sous-collection « Bergman » avec A, B sorti d'arXivReader,
        # un élément sans identifiant arXiv rangé dans arXivReader
        root, sub = self.zotero.named("arXivReader"), self.zotero.named("Toeplitz")
        self.zotero.add_item({"itemType": "preprint", "title": "Review", "archiveID": "arXiv:1003.2523", "collections": [sub]})
        bergman = self.zotero.add_collection("Bergman", root)
        self.zotero.items[a_item]["data"]["collections"].append(bergman)
        self.zotero.items[b_item]["data"]["collections"] = [these]
        self.zotero.add_item({"itemType": "book", "title": "A book", "collections": [root]})

        report = self.run_sync()
        self.assertEqual(self.imported, ["1003.2523"])
        self.assertEqual(report["skipped"], 1)
        self.assertIn("1003.2523", self.folder_of("Toeplitz")["papers"])
        self.assertEqual(self.folder_of("Bergman")["papers"], [a])
        self.assertFalse(db.get_paper(b)["in_library"])  # retiré de la bibliothèque, pas effacé
        self.assertIsNotNone(db.get_paper(b))

        # ici : dossier renommé, A retiré de la bibliothèque, dossier « Bergman » supprimé
        folders.rename(toeplitz["id"], "Berezin–Toeplitz")
        db.update_paper(a, in_library=0)
        folders.delete(self.folder_of("Bergman")["id"])
        self.run_sync()
        self.assertEqual(self.zotero.collections[sub]["data"]["name"], "Berezin–Toeplitz")
        self.assertNotIn(bergman, self.zotero.collections)
        self.assertIn(a_item, self.zotero.items)  # jamais supprimé de Zotero
        self.assertEqual(self.places(a_item), [])
        self.assertEqual(self.places(b_item), ["Thèse"])

    def test_root_deleted_in_zotero(self):
        # collection « arXivReader » supprimée dans Zotero : recréée, la bibliothèque ici reste entière
        a = save("0806.2370", "Toeplitz operators")
        self.run_sync()
        root = self.zotero.named("arXivReader")
        self.zotero.collections.pop(root)
        for item in self.zotero.items.values():
            item["data"]["collections"] = []
        self.run_sync()
        self.assertTrue(db.get_paper(a)["in_library"])
        new_root = self.zotero.named("arXivReader")
        self.assertNotEqual(new_root, root)
        self.assertTrue(any(new_root in i["data"]["collections"] for i in self.zotero.items.values()))
        self.assertEqual(len(self.zotero.items), 1)  # l'élément déjà créé est repris, pas dupliqué

    def test_trashed_in_zotero(self):
        a = save("0806.2370", "Toeplitz operators")
        self.run_sync()
        item = next(iter(self.zotero.items.values()))
        item["data"]["deleted"] = 1
        self.run_sync()
        self.assertFalse(db.get_paper(a)["in_library"])

    def test_massive_removal_waits_for_manual_sync(self):
        # automatique : Zotero ne montre plus aucun article (réponse incomplète ?) : rien n'est retiré ici
        ids = [save(f"2101.0000{i}", f"Paper {i}") for i in range(8)]
        folders.create("A", ids[:2]), folders.create("B", ids[2:4]), folders.create("C", ids[4:6])
        self.run_sync()
        for item in self.zotero.items.values():
            item["data"]["collections"] = []
        for name in ("A", "B", "C"):
            self.zotero.collections.pop(self.zotero.named(name))
        report = zotero.sync("a" * 24, http=self.zotero, importer=self.importer, careful=True)
        self.assertEqual(report["removedHere"], 0)
        self.assertTrue(all(db.get_paper(i)["in_library"] for i in ids))
        self.assertEqual(sorted(f["name"] for f in folders.list_folders()), ["A", "B", "C"])
        self.assertEqual(self.folder_of("A")["papers"], ids[:2])
        # « Synchroniser maintenant » : appliqué ; les articles des dossiers supprimés restent (remis à la racine, comme
        # à la corbeille de Zotero : on ne peut pas savoir si l'élément a été retiré), les deux autres sont retirés
        report = self.run_sync()
        self.assertEqual(report["removedHere"], 2)
        self.assertEqual(folders.list_folders(), [])
        self.assertTrue(all(db.get_paper(i)["in_library"] for i in ids[:6]))

    def item_of(self, arxiv_id):
        return next(k for k, i in self.zotero.items.items() if zotero.arxiv_of(i["data"]) == arxiv_id and not i["data"].get("deleted"))

    def test_refused_write_is_retried(self):
        # rangé ici ; l'écriture dans Zotero est refusée (élément changé entre-temps) : ni perdu ni défait
        a = save("0806.2370", "Toeplitz operators")
        folder = folders.create("Toeplitz")
        self.run_sync()
        folders.set_member(folder["id"], a, True)
        self.zotero.refuse.add(self.item_of("0806.2370"))
        report = self.run_sync()
        self.assertEqual(report["toZotero"], 0)
        self.zotero.refuse.clear()
        self.run_sync()
        self.assertEqual(self.folder_of("Toeplitz")["papers"], [a])
        self.assertEqual(self.places(self.item_of("0806.2370")), ["Toeplitz", "arXivReader"])

    def test_duplicates_merged_in_zotero(self):
        # deux éléments du même article dans « arXivReader » ; Zotero fusionne : l'ancien à la corbeille, l'autre gardé
        a = save("0806.2370", "Toeplitz operators")
        self.run_sync()
        first = self.item_of("0806.2370")
        root = self.zotero.named("arXivReader")
        second = self.zotero.add_item({"itemType": "journalArticle", "title": "Toeplitz operators (published)", "DOI": "10.48550/arXiv.0806.2370",
                                       "collections": [root]})
        self.assertEqual(self.run_sync()["duplicates"], 1)
        self.zotero.items[first]["data"]["deleted"] = 1
        self.run_sync()
        self.assertTrue(db.get_paper(a)["in_library"])
        self.assertEqual(zotero._saved()[0][a], second)

    def test_nested_subcollection_and_folder_name(self):
        # élément déplacé dans une sous-collection plus profonde : reste dans le dossier ; nom à deux espaces : pas
        # renommé à chaque passage
        a = save("0806.2370", "Toeplitz operators")
        folders.create("Toeplitz", [a])
        self.run_sync()
        sub = self.zotero.named("Toeplitz")
        old = self.zotero.add_collection("Old", sub)
        self.zotero.items[self.item_of("0806.2370")]["data"]["collections"] = [old]
        self.zotero.collections[sub]["data"]["name"] = "Berezin  Toeplitz"
        self.run_sync()
        self.assertEqual(self.folder_of("Berezin Toeplitz")["papers"], [a])
        self.assertTrue(db.get_paper(a)["in_library"])
        self.assertEqual(self.run_sync()["folders"], 0)

    def test_folder_deleted_here_while_filled_in_zotero(self):
        # dossier supprimé ici alors qu'un élément vient d'y être rangé dans Zotero : le dossier revient, avec lui
        a = save("0806.2370", "Toeplitz operators")
        folder = folders.create("Toeplitz", [a])
        self.run_sync()
        self.zotero.add_item({"itemType": "preprint", "title": "Review", "archiveID": "arXiv:1003.2523", "collections": [self.zotero.named("Toeplitz")]})
        folders.delete(folder["id"])
        self.run_sync()
        self.assertIn("1003.2523", self.folder_of("Toeplitz")["papers"])
        self.assertIn(self.zotero.named("Toeplitz"), self.zotero.collections)

    def test_folder_deleted_with_a_book_or_a_duplicate(self):
        """Élément jamais lié (sans identifiant arXiv, ou second élément d'un article) rangé dans un dossier : vu à la
        dernière synchronisation, il ne fait plus revenir le dossier supprimé ; rangé depuis, si."""
        a = save("0806.2370", "Toeplitz operators")
        folder = folders.create("Toeplitz", [a])
        self.run_sync()
        key = self.zotero.named("Toeplitz")
        for extra in ({"itemType": "book", "title": "Holomorphic Morse inequalities"},
                      {"itemType": "preprint", "title": "Again", "archiveID": "arXiv:0806.2370"}):
            self.zotero.add_item({**extra, "collections": [key]})
        report = self.run_sync()
        self.assertEqual((report["skipped"], report["duplicates"]), (1, 1))
        folders.delete(folder["id"])
        self.run_sync()
        self.assertEqual(folders.list_folders(), [])
        self.assertNotIn(key, self.zotero.collections)
        # un livre rangé depuis la dernière synchronisation : le dossier revient, avec sa sous-collection
        folder = folders.create("Toeplitz", [a])
        self.run_sync()
        self.zotero.add_item({"itemType": "book", "title": "New book", "collections": [self.zotero.named("Toeplitz")]})
        folders.delete(folder["id"])
        self.run_sync()
        self.assertEqual([f["name"] for f in folders.list_folders()], ["Toeplitz"])
        folders.delete(self.folder_of("Toeplitz")["id"])  # désormais vu
        self.run_sync()
        self.assertEqual(folders.list_folders(), [])

    def test_folder_deleted_keeps_its_papers(self):
        """Élément rangé seulement dans une sous-collection : le dossier supprimé (ici ou dans Zotero), l'article reste
        dans la bibliothèque et son élément revient à la racine « arXivReader » (pas pris pour un retrait)."""
        for side in ("here", "zotero", "zotero-emptied"):
            with self.subTest(side=side):
                self.tearDown()
                self.setUp()
                self.run_sync()
                self.zotero.add_item({"itemType": "preprint", "title": "Review", "archiveID": "arXiv:1003.2523", "collections": []})
                folder = folders.create("Toeplitz")
                self.run_sync()
                key = self.zotero.named("Toeplitz")
                item = next(k for k, i in self.zotero.items.items() if i["data"].get("archiveID") == "arXiv:1003.2523")
                self.zotero.items[item]["data"]["collections"] = [key]  # rangé dans Zotero, seulement dans le dossier
                self.run_sync()
                self.assertIn("1003.2523", self.folder_of("Toeplitz")["papers"])
                if side == "here":
                    folders.delete(folder["id"])
                    report = self.run_sync()
                elif side == "zotero":  # Zotero 7 : la sous-collection à la corbeille, l'élément la porte encore
                    self.zotero.collections[key]["data"]["deleted"] = True
                    report = self.run_sync()
                else:  # Zotero 6, ou corbeille vidée : supprimée pour de bon, l'élément ne la porte plus (même résultat)
                    self.zotero.request("DELETE", f"{zotero.API}/users/7/collections/{key}", headers={"Zotero-API-Key": "a" * 24})
                    self.assertNotIn(key, self.zotero.items[item]["data"]["collections"])
                    report = self.run_sync()
                self.assertEqual(report["removedHere"], 0)
                self.assertTrue(db.get_paper("1003.2523")["in_library"])
                self.assertIn("arXivReader", self.places(item))
                self.assertEqual(self.run_sync()["removedHere"], 0)  # et ensuite
                self.assertTrue(db.get_paper("1003.2523")["in_library"])

    def test_refused_rescue_is_retried(self):
        """Remise à la racine refusée (élément changé entre-temps) : l'article reste, et elle est refaite ensuite."""
        self.run_sync()
        self.zotero.add_item({"itemType": "preprint", "title": "Review", "archiveID": "arXiv:1003.2523", "collections": []})
        folder = folders.create("Toeplitz")
        self.run_sync()
        item = next(k for k, i in self.zotero.items.items() if i["data"].get("archiveID") == "arXiv:1003.2523")
        self.zotero.items[item]["data"]["collections"] = [self.zotero.named("Toeplitz")]
        self.run_sync()
        folders.delete(folder["id"])
        self.zotero.refuse.add(item)
        self.assertEqual(self.run_sync()["removedHere"], 0)
        self.zotero.refuse.clear()
        self.assertEqual(self.run_sync()["removedHere"], 0)
        self.assertTrue(db.get_paper("1003.2523")["in_library"])
        self.assertIn("arXivReader", self.places(item))
        self.assertEqual(self.run_sync()["removedHere"], 0)

    def test_deleted_or_trashed_item(self):
        # supprimé de Zotero (corbeille vidée) : retiré d'ici, comme à la corbeille ; rajouté ensuite ici : nouvel élément
        a = save("0806.2370", "Toeplitz operators")
        self.run_sync()
        key = self.item_of("0806.2370")
        self.zotero.items.pop(key)
        self.zotero.purged[key] = self.zotero.version
        self.run_sync()
        self.assertFalse(db.get_paper(a)["in_library"])
        db.update_paper(a, in_library=1)
        self.run_sync()
        self.assertEqual(self.places(self.item_of("0806.2370")), ["arXivReader"])

    def test_read_only_key(self):
        with mock.patch.object(self.zotero, "request", side_effect=lambda *a, **k: Answer(200, {"userID": 7, "access": {"user": {"library": True}}})):
            with self.assertRaises(zotero.ZoteroError) as caught:
                self.run_sync()
        self.assertEqual(caught.exception.code, "key")

    def test_arxiv_of(self):
        self.assertEqual(zotero.arxiv_of({"url": "https://arxiv.org/pdf/0806.2370v2"}), "0806.2370")
        self.assertEqual(zotero.arxiv_of({"DOI": "10.48550/arXiv.1003.2523"}), "1003.2523")
        self.assertEqual(zotero.arxiv_of({"extra": "tex.ids: x\narXiv: math/0404494"}), "math/0404494")
        self.assertIsNone(zotero.arxiv_of({"title": "A book", "url": "https://example.org/arxiv"}))


class ManualSync(unittest.TestCase):
    """« Synchroniser maintenant » : la requête répond tout de suite, la synchronisation continue en arrière-plan."""

    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        db.save_settings({"zoteroApiKey": "a" * 24})
        self.client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def finished(self):
        for _ in range(500):
            status = self.client.get("/api/zotero").json()
            if not status["running"]:
                return status
            time.sleep(0.01)
        self.fail("synchronisation toujours en cours")

    def test_answers_before_the_end(self):
        release = threading.Event()
        self.addCleanup(release.set)

        def slow(client, importer, careful):
            release.wait(3)
            raise zotero.ZoteroError("key", "refusée")
        with mock.patch.object(zotero, "_sync", slow):
            answer = self.client.post("/api/zotero/sync", json={})
            self.assertEqual((answer.status_code, answer.json()["running"]), (200, True))
            busy = self.client.post("/api/zotero/sync", json={})
            self.assertEqual((busy.status_code, busy.json()["code"]), (409, "busy"))
            release.set()
            status = self.finished()
        self.assertEqual((status["lastErrorCode"], status["lastError"]), ("key", "refusée"))

    @unittest.skipUnless(shutil.which("node"), "Node absent")
    def test_page_follows_the_sync_until_its_end(self):
        """Les réglages (static/js/zotero.js) : message et bibliothèque rechargée à la fin seulement ; synchronisation
        déjà en cours : suivie, le bouton revient."""
        source = (pathlib.Path(__file__).resolve().parent.parent / "static/js/zotero.js").read_text(encoding="utf-8")
        module = re.sub(r"^import .*$", "", source, flags=re.M).replace("export ", "")
        script = """
const log = [];
let states = [];
const api = {
  zoteroStatus: async () => states.length > 1 ? states.shift() : states[0],
  zoteroSync: async () => { if (busy) throw { code: "busy" }; return { running: true, lastError: "old" }; },
};
const h = (tag, attrs = {}, ...children) => ({ attrs, children, replaceChildren() {} });
const t = (key) => key, tn = t;
const toast = (message) => log.push(message);
const realTimeout = setTimeout;
globalThis.setTimeout = (fn) => realTimeout(fn, 0);
globalThis.dispatchEvent = (event) => log.push(event.type);
const document = { documentElement: {} };
let busy = false;
""" + module + """
const flush = () => new Promise((resolve) => realTimeout(resolve, 30));
const tried = async (answers, isBusy) => {
  states = [{ running: false }];
  let button;
  const box = zoteroSection({ key: () => "a".repeat(24), save: async () => {} });
  box.replaceChildren = (...parts) => { button = parts.at(-1).children[0]; };
  box.isConnected = true;
  await flush();
  states = answers; busy = isBusy; log.length = 0;
  box.redraw();
  button.attrs.onclick();
  await flush();
  return { log: [...log], disabled: button.attrs.disabled, label: button.children[0] };
};
(async () => {
  const running = { running: true }, done = { running: false, lastError: "", report: { fromZotero: 1 } };
  const failed = { running: false, lastError: "x", lastErrorCode: "network" };
  console.log(JSON.stringify([await tried([running, running, done], false), await tried([running, failed], false),
                              await tried([running, running, done], true)]));
})();
"""
        out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True)
        success, failure, busy = json.loads(out.stdout)
        self.assertEqual(success["log"], ["zotero.done", "arxivreader:library-refresh"])
        self.assertEqual(failure["log"], ["zotero.err.unexpected"])
        self.assertEqual(busy["log"], ["zotero.busy"])
        for seen in (success, failure, busy):
            self.assertEqual((seen["disabled"], seen["label"]), (False, "zotero.syncNow"))


if __name__ == "__main__":
    unittest.main()
