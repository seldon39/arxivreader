"""Thèmes des papiers liés choisis par l'assistant IA : consigne, validation de la réponse, stockage lié à la construction
du graphe, route — l'assistant est simulé (aucune requête)."""

import asyncio
import json
import pathlib
import tempfile
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import ai, aithemes, db, main, related

NODES = [{"id": f"id{i}", "arxivId": None, "doi": None, "title": f"Paper number {i}", "year": 2000 + i, "citations": 10 * i,
          "authors": [f"Ann Surname{i}"], "rel": "ref", "score": 10.0 - i} for i in range(1, 9)]
EDGES = [["id1", "id2", 5, 1], ["id2", "id3", 9, 1], ["id1", "id3", 2, 1], ["id5", "id6", 4, 1], ["id6", "id7", 6, 1]]
ORIGIN = {"id": "arXiv:0806.2370", "arxivId": "0806.2370", "doi": None, "title": "Toeplitz operators", "year": 2008, "citations": 3, "authors": ["X. Ma"]}


def graph(built="2026-11-01 10:00:00"):
    return {"format": related.FORMAT, "origin": dict(ORIGIN), "nodes": [dict(n) for n in NODES], "edges": [list(e) for e in EDGES],
            "prior": [], "derivative": [], "builtAt": built}


def answer(**fields):
    return json.dumps({"themes": [{"name": "Bergman kernels", "papers": ["p01", "p02", "p03"]}, {"name": "Random matrices", "papers": ["p05", "p06", "p07"]}],
                       "general": ["p08"], **fields})


class Parse(unittest.TestCase):
    def parse(self, text):
        return aithemes.parse(text, NODES)

    def test_fences_and_text_around_the_json(self):
        groups = self.parse("Voici ma réponse :\n```json\n" + answer() + "\n```\nBonne lecture.")
        self.assertEqual([t["name"] for t in groups["themes"]], ["Bergman kernels", "Random matrices"])
        self.assertEqual(groups["themes"][0]["papers"], ["id1", "id2", "id3"])
        self.assertEqual(groups["general"], ["id8", "id4"])  # « general », puis l'article oublié
        # « p1 », « P007 » : seul le numéro compte
        self.assertEqual(self.parse('{"themes": [{"name": "A", "papers": ["p1", "P007"]}]}')["themes"][0]["papers"], ["id1", "id7"])

    def test_unknown_keys_duplicates_and_missing_papers(self):
        text = json.dumps({"themes": [{"name": "A", "papers": ["p01", "p02", "zz", 7, None], "extra": 1},
                                      {"name": "B", "papers": ["p02", "p03"]}], "general": ["p03", "p09"], "comment": "x"})
        groups = self.parse(text)
        # p02 garde son premier thème ; B, réduit à p03, n'est plus un thème : p03 rejoint les généraux
        self.assertEqual([(t["name"], t["papers"]) for t in groups["themes"]], [("A", ["id1", "id2"])])
        self.assertEqual(groups["general"], ["id3", "id4", "id5", "id6", "id7", "id8"])

    def test_same_names_merged_and_single_papers_general(self):
        text = json.dumps({"themes": [{"name": "Bergman kernels", "papers": ["p01", "p02"]}, {"name": "Lone", "papers": ["p03"]},
                                      {"name": "bergman  kernels", "papers": ["p04"]}, {"name": "Other", "papers": ["p05", "p06"]}]})
        groups = self.parse(text)
        self.assertEqual([(t["name"], t["papers"]) for t in groups["themes"]], [("Bergman kernels", ["id1", "id2", "id4"]), ("Other", ["id5", "id6"])])
        self.assertEqual(groups["general"], ["id3", "id7", "id8"])

    def test_huge_key_number_is_ignored(self):
        groups = self.parse(json.dumps({"themes": [{"name": "A", "papers": ["p01", "p02", "p" + "1" * 5000]}]}))
        self.assertEqual(groups["themes"][0]["papers"], ["id1", "id2"])

    def test_empty_names_are_rejected(self):
        groups = self.parse(json.dumps({"themes": [{"name": "  ", "papers": ["p01"]}, {"name": "Real", "papers": ["p02", "p03"]}, {"papers": ["p04"]}]}))
        self.assertEqual([t["name"] for t in groups["themes"]], ["Real"])
        self.assertIn("id1", groups["general"])

    def test_at_most_six_themes_the_largest_kept(self):
        nodes = [{"id": f"id{i}", "title": f"Paper {i}"} for i in range(1, 17)]
        themes = [{"name": f"T{i}", "papers": [f"p{2 * i - 1:02d}", f"p{2 * i:02d}"]} for i in range(1, 8)]
        themes[6]["papers"] += ["p15", "p16"]  # le septième est le plus grand
        groups = aithemes.parse(json.dumps({"themes": themes}), nodes)
        self.assertEqual(len(groups["themes"]), 6)
        self.assertEqual(groups["themes"][0]["name"], "T7")
        self.assertEqual(groups["general"], ["id11", "id12"])  # T6 (le dernier des petits) retombe dans les autres

    def test_nothing_usable(self):
        for text in ("pas de JSON", "", '{"themes": []}', '{"themes": "x"}', '{"themes": [{"name": "A", "papers": ["zz"]}]}',
                     '{"name": "A"}', '{"themes": [', json.dumps({"themes": [{"name": "", "papers": ["p01"]}], "general": ["p02"]})):
            with self.subTest(text=text), self.assertRaises(aithemes.Invalid) as caught:
                self.parse(text)
            self.assertEqual(caught.exception.code, "bad-answer")

    def test_a_homogeneous_graph_is_one_theme(self):
        groups = self.parse(json.dumps({"themes": [{"name": "Toeplitz operators", "papers": [f"p0{i}" for i in range(1, 9)]}], "general": []}))
        found, rank = aithemes.assemble(groups, NODES, EDGES)
        self.assertEqual(len(found), 1)
        self.assertEqual(set(rank.values()), {0})


class Assemble(unittest.TestCase):
    def test_central_is_the_most_linked_member(self):
        found, rank = aithemes.assemble({"themes": [{"name": "A", "papers": ["id1", "id2", "id3"]}, {"name": "B", "papers": ["id5", "id6", "id7"]}],
                                         "general": ["id4", "id8"]}, NODES, EDGES)
        self.assertEqual([(t["name"], t["count"], t["central"], t["around"]) for t in found[:2]],
                         [("A", 3, "id2", "Surname2 2002"), ("B", 3, "id6", "Surname6 2006")])
        self.assertEqual((found[2]["others"], found[2]["general"], found[2]["name"], found[2]["central"]), (True, True, None, None))
        self.assertEqual((rank["id1"], rank["id6"], rank["id8"]), (0, 1, 2))


class Prompt(unittest.TestCase):
    def test_criterion_keys_and_hint(self):
        data = graph()
        data["themes"] = [{"name": "Auto A", "count": 3, "others": False}]
        for n in data["nodes"]:
            n["theme"] = 0 if n["id"] in ("id1", "id2") else None
        system, prompt = aithemes.build_prompt(data, "fr")
        self.assertIn("ONE theme — do not split a homogeneous field into artificial sub-themes", system)
        self.assertIn('"Markov chains and mixing times"', system)
        self.assertIn("French", system)
        self.assertIn("p01 | Ann Surname1 | 2001 | 10 | Paper number 1", prompt)
        self.assertIn("p08 | Ann Surname8", prompt)
        self.assertIn("Toeplitz operators", prompt)
        self.assertIn("- Auto A: p01, p02", prompt)


class Stored(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.groups = {"themes": [{"name": "A", "papers": ["id1", "id2", "id3"]}], "general": [n["id"] for n in NODES[3:]]}

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def test_reused_only_for_the_same_build(self):
        aithemes.save("0806.2370", "2026-11-01 10:00:00", "opus", "fr", self.groups)
        found = aithemes.stored("0806.2370", graph())
        self.assertEqual((found["model"], found["language"], found["themes"][0]["name"]), ("opus", "fr", "A"))
        self.assertTrue(found["createdAt"])
        self.assertIsNone(aithemes.stored("0806.2370", graph(built="2026-11-02 10:00:00")))  # graphe reconstruit depuis
        self.assertIsNone(aithemes.stored("0806.2370", graph(built=None)))                    # graphe non gardé
        self.assertIsNone(aithemes.stored("1001.0001", graph()))                              # autre article

    def test_ids_must_still_match(self):
        aithemes.save("0806.2370", "2026-11-01 10:00:00", "opus", "fr", self.groups)
        smaller = graph()
        smaller["nodes"] = smaller["nodes"][:-1]
        self.assertIsNone(aithemes.stored("0806.2370", smaller))
        other = graph()
        other["nodes"][0]["id"] = "idX"
        self.assertIsNone(aithemes.stored("0806.2370", other))

    def test_annotate_adds_ai_themes_next_to_the_automatic_ones(self):
        aithemes.save("0806.2370", "2026-11-01 10:00:00", "sonnet", "en", self.groups)
        data = related.annotate(graph())
        self.assertIn("themes", data)                                # automatiques : toujours là
        self.assertEqual(data["aiThemes"]["model"], "sonnet")
        self.assertEqual([n["aiTheme"] for n in data["nodes"]], [0, 0, 0] + [1] * 5)
        self.assertEqual(data["aiThemes"]["themes"][1]["general"], True)
        aithemes.save("0806.2370", "autre construction", "sonnet", "en", self.groups)
        again = related.annotate(graph())
        self.assertNotIn("aiThemes", again)
        self.assertNotIn("aiTheme", again["nodes"][0])


def last_line(reply):
    """Dernière ligne de la réponse NDJSON de /api/related/themes (les lignes vides ne servent qu'à tenir la connexion)."""
    return json.loads([line for line in reply.text.split("\n") if line.strip()][-1])


class Route(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        related._ensure()
        self.client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def keep(self):
        # construit il y a une heure (heure UTC, comme built_at) : un graphe gardé plus de related.KEEP_DAYS jours est
        # oublié, une date fixe ferait échouer le test passé ce délai
        built = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() - 3600))
        with db.connect() as connection:
            connection.execute("INSERT INTO related_graphs (arxiv_id, data, built_at) VALUES (?, ?, ?)",
                               ("0806.2370", json.dumps(graph(built=None)), built))

    def fake(self, text, seen=None):
        async def stream(system, prompt, model, *args, **kwargs):
            if seen is not None:
                seen.update(system=system, prompt=prompt, model=model)
            for i in range(0, len(text), 40):  # en plusieurs morceaux
                yield text[i:i + 40]
        return mock.patch.object(ai, "stream_answer", stream)

    def test_happy_path(self):
        self.keep()
        seen = {}
        with self.fake("```json\n" + answer() + "\n```", seen):
            reply = self.client.post("/api/related/themes", json={"arxivId": "0806.2370", "model": "sonnet", "language": "en"})
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.headers["content-type"], "application/x-ndjson")
        body = last_line(reply)["graph"]
        self.assertEqual(seen["model"], "sonnet")
        self.assertIn("English", seen["system"])
        self.assertEqual(body["aiThemes"]["model"], "sonnet")
        self.assertEqual([t["name"] for t in body["aiThemes"]["themes"]], ["Bergman kernels", "Random matrices", None])
        self.assertEqual(body["nodes"][0]["aiTheme"], 0)
        again = related.annotate(related.kept("0806.2370"))           # gardé : retrouvé avec le graphe
        self.assertEqual(again["aiThemes"]["themes"][0]["count"], 3)

    def test_slow_assistant_keeps_the_connection_alive(self):
        # WebKit abandonne une requête restée environ une minute sans rien recevoir : des lignes vides en attendant
        self.keep()
        async def slow(system, prompt, model, *args, **kwargs):
            await asyncio.sleep(0.3)
            yield answer()
        with mock.patch.object(ai, "stream_answer", slow), mock.patch.object(main, "THEMES_KEEPALIVE", 0.05):
            reply = self.client.post("/api/related/themes", json={"arxivId": "0806.2370", "model": "sonnet", "language": "en"})
        self.assertTrue(reply.text.startswith("\n\n"), repr(reply.text[:20]))
        self.assertEqual(last_line(reply)["graph"]["aiThemes"]["model"], "sonnet")

    def test_errors(self):
        self.keep()
        body = {"arxivId": "0806.2370", "model": "opus", "language": "fr"}
        async def failing(*args, **kwargs):
            raise ai.AIError("Not installed", "missing")
            yield ""
        with mock.patch.object(ai, "stream_answer", failing):
            reply = self.client.post("/api/related/themes", json=body)
        self.assertEqual(last_line(reply)["code"], "missing")
        with self.fake("Je ne sais pas."):                              # réponse sans JSON
            reply = self.client.post("/api/related/themes", json=body)
        self.assertEqual(last_line(reply)["code"], "bad-answer")
        self.assertNotIn("aiThemes", related.annotate(related.kept("0806.2370")))  # rien n'est gardé
        self.assertEqual(self.client.post("/api/related/themes", json={**body, "model": "../x"}).status_code, 400)
        self.assertEqual(self.client.post("/api/related/themes", json={**body, "arxivId": "1001.0001"}).json()["code"], "no-graph")

    def test_abandoned_request_keeps_nothing(self):
        data = related.annotate(graph())
        async def gone():
            return True
        with self.fake(answer()):
            self.assertIsNone(asyncio.run(aithemes.generate("0806.2370", data, "opus", "fr", gone)))
        self.assertIsNone(aithemes.stored("0806.2370", data))


    def test_silent_assistant_is_stopped_when_the_page_gives_up(self):
        """L'assistant ne dit rien (réflexion, modèle lent) : la page qui renonce arrête quand même la demande."""
        data = related.annotate(graph())
        stopped = asyncio.Event()

        async def silent(*args, **kwargs):
            try:
                await asyncio.sleep(60)
                yield answer()
            finally:
                stopped.set()  # flux fermé : le programme de l'assistant est arrêté (providers._run)

        calls = []
        async def gone():
            calls.append(1)
            return len(calls) > 1  # la page renonce à la deuxième seconde

        async def run():
            result = await aithemes.generate("0806.2370", data, "opus", "fr", gone)
            return result, stopped.is_set()

        with mock.patch.object(aithemes, "WATCH", 0.01), mock.patch.object(ai, "stream_answer", silent):
            self.assertEqual(asyncio.run(asyncio.wait_for(run(), 5)), (None, True))
        self.assertIsNone(aithemes.stored("0806.2370", data))

    def test_timeout(self):
        data = related.annotate(graph())

        async def silent(*args, **kwargs):
            await asyncio.sleep(60)
            yield answer()

        with mock.patch.object(aithemes, "WATCH", 0.01), mock.patch.object(aithemes, "TIMEOUT", 0.05), \
                mock.patch.object(ai, "stream_answer", silent):
            with self.assertRaises(ai.AIError) as caught:
                asyncio.run(asyncio.wait_for(aithemes.generate("0806.2370", data, "opus", "fr"), 5))
        self.assertEqual(caught.exception.code, "timeout")

    def test_graph_rebuilt_meanwhile_is_not_kept(self):
        data = related.annotate(graph())

        async def rebuilt():
            return "2026-11-02 09:00:00"

        with self.fake(answer()):
            with self.assertRaises(ai.AIError) as caught:
                asyncio.run(aithemes.generate("0806.2370", data, "opus", "fr", current=rebuilt))
        self.assertEqual(caught.exception.code, "stale-graph")
        self.assertIsNone(aithemes.stored("0806.2370", data))


if __name__ == "__main__":
    unittest.main()
