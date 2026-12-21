"""Serveur : protections des requêtes, ré-analyse des articles enregistrés, petites fonctions sensibles."""

import contextlib
import gzip
import json
import pathlib
import tempfile
import unittest

import httpx
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app import db, library, main, relevance, texsource
from app.structure import STRUCTURE_VERSION, extract_structure

BASE = f"http://{main.HOST}:{main.PORT}"


class Requests(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.client = TestClient(main.app, base_url=BASE)

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def test_local_only(self):
        self.assertEqual(self.client.get("/api/settings").status_code, 200)
        self.assertEqual(TestClient(main.app, base_url="http://evil.example:8710").get("/api/settings").status_code, 403)
        self.assertEqual(self.client.get("/api/settings", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        self.assertEqual(self.client.get("/api/settings", headers={"Sec-Fetch-Site": "same-origin"}).status_code, 200)
        put = lambda **kw: self.client.put("/api/settings", **kw).status_code
        self.assertEqual(put(json={"theme": "dark"}, headers={"Origin": "http://evil.example"}), 403)
        self.assertEqual(put(content='{"theme": "dark"}', headers={"Content-Type": 'text/plain; x="application/json"'}), 415)
        self.assertEqual(put(json={"theme": "dark"}), 200)

    def test_validation(self):
        self.assertEqual(self.client.put("/api/settings", json={"feedCategories": "math.DG"}).status_code, 400)
        self.assertEqual(self.client.put("/api/settings", json={"feedCategories": ["math.DG", "math-ph"]}).status_code, 200)
        self.assertEqual(self.client.get("/api/feed?day=2026-13-45").status_code, 400)
        self.assertEqual(self.client.get("/api/papers/bad%0A").status_code, 400)
        self.assertEqual(self.client.put("/api/papers/none/proofs/x", json={"mode": "immediate"}).status_code, 404)

    def test_no_route_erases_a_paper(self):  # notes et échanges partiraient avec ; la page ne fait que retirer
        db.save_paper({"id": "a1", "arxiv_id": "a1", "version": 1, "title": "T", "authors": [], "abstract": "", "categories": []})
        self.assertEqual(self.client.delete("/api/papers/a1", headers={"Content-Type": "application/json"}).status_code, 405)
        self.assertIsNotNone(db.get_paper("a1"))


class Settings(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.client = TestClient(main.app, base_url=BASE)

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def test_values_are_checked(self):
        put = lambda values: self.client.put("/api/settings", json=values).status_code  # noqa: E731
        self.assertEqual(put({"notifyFollowed": "false"}), 400)
        self.assertEqual(put({"notifyFollowed": False, "theme": "dark", "fontSize": 18, "panelWidth": None}), 200)
        self.assertEqual(put({"theme": "purple"}), 400)
        self.assertEqual(put({"s2ApiKey": "clé"}), 400)

    def test_link_only_recommendations(self):
        from app import feed
        with db.connect() as connection:
            connection.execute("INSERT INTO feed_items (key, arxiv_id, title, authors) VALUES ('2601.00001', '2601.00001', 't', '[]')")
        self.assertEqual(self.client.post("/api/feed/arxiv", json={"key": "2601.00001", "query": "2601.00002"}).status_code, 404)
        self.assertEqual(self.client.post("/api/feed/arxiv", json={"key": "s2:none", "query": "2601.00002"}).status_code, 404)
        with self.assertRaises(ValueError):
            feed.link_arxiv("2601.00001", "2601.00002")

    def test_migration_of_an_old_database(self):
        import sqlite3
        with contextlib.closing(sqlite3.connect(db.DB_PATH)) as connection, connection:  # schéma d'avant : sans author ni applied
            connection.execute("DROP TABLE annotations")
            connection.execute("CREATE TABLE annotations (id INTEGER PRIMARY KEY, paper_id TEXT, kind TEXT, target TEXT, "
                               "color TEXT, quote TEXT, note TEXT, state TEXT, created_at TEXT, updated_at TEXT)")
        db.init()
        db.init()
        with db.connect() as connection:
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(annotations)")}
        self.assertIn("author", columns)


class Reanalysis(unittest.TestCase):
    def setUp(self):
        self.saved = (library.PAPERS, db.DB_PATH, db.LIBRARY)
        library.PAPERS = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = library.PAPERS / "test.db", library.PAPERS
        db.init()

    def tearDown(self):
        library.PAPERS, db.DB_PATH, db.LIBRARY = self.saved

    def test_old_structure_is_reanalysed_with_stable_ids(self):
        html = ('<section id="S1" class="ltx_section"><h2>1. A</h2>'
                '<div id="T1" class="ltx_theorem ltx_theorem_lemma"><h6 class="ltx_title ltx_title_theorem">'
                '<span class="ltx_tag ltx_tag_theorem">Lemma 1.1</span>.</h6><div class="ltx_para"><p>x</p></div></div>'
                '<div class="ltx_proof"><h6 class="ltx_title ltx_title_proof">Proof.</h6><p>y</p></div>'
                '<p id="arx-proof-1">ancien identifiant</p></section>')
        folder = library.paper_dir("p")
        folder.mkdir(parents=True)
        (folder / "content.html").write_text(html, encoding="utf-8")
        (folder / "structure.json").write_text(json.dumps({"version": 0, "nodes": [], "source": "arxiv-html"}), encoding="utf-8")
        structure = library.load_structure("p")
        self.assertEqual(structure["version"], STRUCTURE_VERSION)
        self.assertEqual(structure["source"], "arxiv-html")
        proof_id = structure["nodes"][0]["proofs"][0]
        self.assertNotEqual(proof_id, "arx-proof-1")  # identifiant neuf, jamais un identifiant déjà présent
        saved = (folder / "content.html").read_text(encoding="utf-8")
        self.assertIn(f'id="{proof_id}"', saved)
        again = extract_structure(BeautifulSoup(saved, "html.parser"))
        self.assertEqual(again["nodes"], structure["nodes"])  # seconde analyse : mêmes identifiants
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["content.html", "structure.json"])  # pas de .part


    def test_stored_content_cleaned_once_with_reserved_names(self):
        """content.html enregistré avant le nettoyage : CDATA, styles échappés, identifiants, classes et liens « #/ » de
        l'interface retirés à la lecture, et le fichier réécrit (une page de plusieurs Mo n'est analysée qu'une fois)."""
        from unittest import mock
        from app import sanitize
        db.save_paper({"id": "2101.00002", "arxiv_id": "2101.00002", "version": 1, "title": "T", "authors": [],
                       "abstract": "", "categories": []})
        folder = library.paper_dir("2101.00002")
        folder.mkdir(parents=True)
        (folder / "content.html").write_text(
            '<p>a<![CDATA[ x ]]>b</p><div style="position:fi\\78 ed">1</div><div id="toast" class="cross-open ltx_p">2</div>'
            '<a href="#/settings">3</a><a class="ai-ref" href="#S1">4</a><p id="settings-dialog">5</p>', encoding="utf-8")
        client = TestClient(main.app, base_url=main.BASE if hasattr(main, "BASE") else f"http://{main.HOST}:{main.PORT}")
        with mock.patch.object(library, "ensure_ready"):
            first = client.get("/api/papers/2101.00002/content").text
            for text in ("CDATA", "fixed", 'id="toast"', "cross-open", "#/settings", "ai-ref", "settings-dialog"):
                self.assertNotIn(text, first)
            for text in ("ltx_p", 'href="#S1"', ">5<"):
                self.assertIn(text, first)
            self.assertEqual((folder / "content.html").read_text(encoding="utf-8"), first)  # réécrit
            with mock.patch.object(sanitize, "BeautifulSoup", side_effect=AssertionError("analysé de nouveau")):
                self.assertEqual(client.get("/api/papers/2101.00002/content").text, first)


class Helpers(unittest.TestCase):
    def test_s2_key(self):
        self.assertEqual(relevance.s2_key(None, "math/0601001"), "ArXiv:math/0601001")
        self.assertEqual(relevance.s2_key(None, "2606.24503"), "ArXiv:2606.24503")
        self.assertEqual(relevance.s2_key(None, "10.1063/1.4870869"), "DOI:10.1063/1.4870869")
        self.assertEqual(relevance.s2_key(None, "s2:abc"), "abc")
        self.assertIsNone(relevance.s2_key(None, "a book title"))

    def test_offline_code(self):
        """Pas de réseau (adresse introuvable) : code « offline », que la page traduit en clair ; autre échec : tel quel."""
        offline = main._failed(httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known"))
        self.assertEqual((offline.status_code, json.loads(offline.body)["code"]), (502, "offline"))
        self.assertNotIn("code", json.loads(main._failed(httpx.ReadError("reset")).body))
        for error in (httpx.ConnectTimeout("t"), httpx.ReadTimeout("t")):  # sans réponse : « hors ligne », pas le nom de la classe
            self.assertEqual(json.loads(main._failed(error).body)["code"], "offline")

    def test_bounded_decompression(self):
        bomb = gzip.compress(b"\\documentclass{article}" + b" " * (texsource.MAX_FILE_BYTES + 10))
        self.assertIsNone(texsource.analyze_source(bomb))


if __name__ == "__main__":
    unittest.main()


class Replace(unittest.TestCase):
    """Réimport : dossier bloqué un instant (Windows) puis libéré, ou bloqué pour de bon (ancienne version gardée)."""

    def test_rename_retries_then_rolls_back(self):
        from unittest import mock
        tmp = pathlib.Path(tempfile.mkdtemp())
        source, target = tmp / "a", tmp / "b"
        source.mkdir()
        real = pathlib.Path.rename
        failures = iter([PermissionError("busy"), PermissionError("busy")])

        def flaky(self, other):
            error = next(failures, None)
            if error:
                raise error
            return real(self, other)
        with mock.patch.object(pathlib.Path, "rename", flaky), mock.patch.object(library.time, "sleep"):
            library._rename(source, target)
        self.assertTrue(target.exists() and not source.exists())
        with mock.patch.object(pathlib.Path, "rename", side_effect=PermissionError("busy")), \
             mock.patch.object(library.time, "sleep"), self.assertRaises(PermissionError):
            library._rename(target, source)
        self.assertTrue(target.exists())
