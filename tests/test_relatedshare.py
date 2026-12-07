"""« Copier pour une IA » (papiers liés) : sélection des articles avec résumé, texte Markdown, route — réseau simulé."""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import crosscheck, db, main, related, relatedshare
from app.arxiv import Metadata


def node(pid, score, cites, theme, arxiv=None, year=2010):
    return {"id": pid, "arxivId": arxiv, "doi": None, "title": f"Paper {pid} on $\\eta$-forms", "year": year, "citations": cites,
            "authors": ["A. Author", "B. Author", "C. Author", "D. Author"], "score": score, "rel": "second", "theme": theme}


def graph(nodes, themes):
    return {"format": related.FORMAT, "limit": 40, "origin": {"id": "arXiv:2611.39671", "arxivId": "2611.39671", "doi": None,
            "title": "Localization formula", "year": 2026, "citations": 3, "authors": ["Bo Liu", "Xiaonan Ma"]},
            "nodes": nodes, "edges": [[nodes[0]["id"], nodes[1]["id"], 9, 1], [nodes[0]["id"], nodes[2]["id"], 4, 1]],
            "prior": [{**node("Q1", 0, 900, None), "links": ["a", "b", "c"]}], "derivative": [], "themes": themes,
            "candidates": 300, "withReferences": 250, "builtAt": "2026-12-07 10:00:00"}


class Selection(unittest.TestCase):
    def test_importance_balances_closeness_and_citations(self):
        nodes = [node("close", 40, 0, 0), node("cited", 0, 10000, 0), node("both", 40, 10000, 0)]
        weight = relatedshare.importance(nodes)
        self.assertAlmostEqual(weight["both"], 1.0)
        self.assertAlmostEqual(weight["close"], 0.5)
        self.assertAlmostEqual(weight["cited"], 0.5)

    def test_citations_per_year(self):
        # 1 000 citations en 40 ans (25 par an) contre 100 en 2 ans (50 par an) : le récent passe devant le classique
        nodes = [node("classic", 10, 1000, 0, year=1987), node("recent", 10, 100, 0, year=2025), node("unknown", 10, 100, 0, year=None)]
        weight = relatedshare.importance(nodes, 2026)
        self.assertGreater(weight["recent"], weight["classic"])
        self.assertAlmostEqual(weight["recent"], 1.0)
        self.assertLess(weight["unknown"], weight["classic"])  # sans année : âge du plus ancien (100 / 40 par an)
        self.assertGreater(weight["classic"], relatedshare.importance([*nodes, node("old", 10, 30, 0, year=1987)], 2026)["old"])

    def test_every_theme_gets_a_place_then_dhondt(self):
        themes = [{"name": "big", "others": False}, {"name": "small", "others": False}, {"name": None, "others": True}]
        nodes = ([node(f"b{i}", 30 - i, 100, 0) for i in range(12)] + [node("s0", 2, 1, 1), node("s1", 1, 1, 1)]
                 + [node(f"o{i}", 1, 1, 2) for i in range(5)])
        chosen = relatedshare.select(nodes, themes, {n["id"]: n["theme"] for n in nodes}, 6)
        self.assertEqual(len(chosen), 6)
        self.assertIn("s0", chosen)          # petit thème : au moins une place, son article le plus important
        self.assertNotIn("s1", chosen)
        self.assertEqual(sum(c.startswith("b") for c in chosen), 5)  # le reste au thème le plus lourd
        self.assertEqual(chosen[:5], [f"b{i}" for i in range(5)])    # ses plus importants, dans l'ordre du graphe

    def test_pinned_always_included(self):
        themes = [{"name": "big", "others": False}, {"name": "small", "others": False}]
        nodes = [node(f"b{i}", 30 - i, 100, 0) for i in range(10)] + [node("s0", 2, 1, 1), node("s1", 1, 1, 1)]
        theme_of = {n["id"]: n["theme"] for n in nodes}
        chosen = relatedshare.select(nodes, themes, theme_of, 4, pinned=["b9", "s1"])
        self.assertEqual(len(chosen), 4)
        self.assertIn("b9", chosen)                    # le moins important du gros thème, épinglé
        self.assertIn("s1", chosen)                    # épinglé : le petit thème a déjà sa place, s0 n'en prend pas
        self.assertNotIn("s0", chosen)
        self.assertEqual(sorted(relatedshare.select(nodes, themes, theme_of, 2, pinned=["b5", "b6", "b7"])), ["b5", "b6", "b7"])
        self.assertEqual(len(relatedshare.select(nodes, themes, theme_of, 4, pinned=["unknown"])), 4)

    def test_quota_capped_by_theme_size_and_graph_size(self):
        themes = [{"name": "a", "others": False}, {"name": "b", "others": False}]
        nodes = [node("a0", 10, 10, 0), node("b0", 5, 5, 1), node("b1", 4, 4, 1)]
        self.assertEqual(relatedshare.select(nodes, themes, {n["id"]: n["theme"] for n in nodes}, 15), ["a0", "b0", "b1"])

    def test_more_themes_than_places(self):
        themes = [{"name": str(i), "others": False} for i in range(4)]
        nodes = [node(f"t{i}", 10 * (i + 1), 10, i) for i in range(4)]
        chosen = relatedshare.select(nodes, themes, {n["id"]: n["theme"] for n in nodes}, 2)
        self.assertEqual(chosen, ["t2", "t3"])  # les deux thèmes les plus lourds

    def test_single_field_without_themes(self):
        nodes = [node(f"n{i}", 20 - i, 10, None) for i in range(30)]
        self.assertEqual(relatedshare.select(nodes, [], {n["id"]: None for n in nodes}, 15), [f"n{i}" for i in range(15)])


class Text(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        relatedshare._abstracts.clear()
        crosscheck._works.clear()
        self.checking = mock.patch.object(crosscheck, "check", return_value=({}, False))  # contrôle : TestCheck
        self.checking.start()

    def tearDown(self):
        self.checking.stop()
        crosscheck._works.clear()
        db.DB_PATH, db.LIBRARY = self.saved
        relatedshare._abstracts.clear()

    def build(self):
        themes = [{"name": "eta invariants", "count": 25, "central": "n0", "around": None, "others": False},
                  {"name": None, "count": 15, "central": "n25", "around": "Bismut 1990", "others": False}]
        nodes = [node(f"n{i}", 40 - i, 10 * i, 0 if i < 25 else 1, arxiv=f"1001.{i:04d}" if i % 2 else None) for i in range(40)]
        return graph(nodes, themes)

    def latest(self, ids):
        return {i: Metadata(arxiv_id=i, version=1, title="t", authors=[], abstract=f"Abstract of {i}.", published="", updated="",
                            categories=[], primary_category="", doi="", journal_ref="", comment="") for i in ids}

    def test_markdown(self):
        data = self.build()
        with mock.patch.object(relatedshare, "fetch_latest", side_effect=self.latest) as arxiv, \
                mock.patch.object(relatedshare, "_from_s2", side_effect=lambda ids, key: {i: f"S2 abstract {i}." for i in ids}) as s2, \
                mock.patch.object(relatedshare, "_from_openalex", side_effect=AssertionError):
            out = relatedshare.markdown(data, "auto", "fr")
        text = out["text"]
        self.assertEqual((out["count"], out["abstracts"], out["missing"]), (40, 15, 0))
        self.assertEqual(arxiv.call_count, 1)  # une requête à arXiv pour tous, une à Semantic Scholar pour le reste
        self.assertEqual(s2.call_count, 1)
        self.assertIn("# Papiers liés à « Localization formula »", text)
        self.assertIn("> Abstract of 2611.39671.", text)  # résumé de l'article d'origine
        self.assertIn("### 1. eta invariants (25 articles, article central : p01)", text)
        self.assertIn("### 2. Autour de Bismut 1990", text)
        self.assertIn("liés : p02, p03", text)
        self.assertIn("A. Author et al. (2010). *Paper n0 on $\\eta$-forms*.", text)
        self.assertIn("## Travaux antérieurs", text)
        self.assertEqual(text.count("\n### ["), 15)
        self.assertIn("thème : Autour de Bismut 1990", text)  # le petit thème a sa place dans la sélection
        self.assertIn("seuls le titre et les métadonnées. Un résumé est une annonce des auteurs, pas un énoncé vérifié.", text)
        self.assertIn("arXiv:2611.39671 · résumé : arXiv", text)                     # source du résumé de l'article d'origine
        self.assertRegex(text, r"\nA\. Author et al\. \(2010\) · arXiv:1001\.\d{4} · thème : [^·]+ · résumé : arXiv\n")
        self.assertRegex(text, r"\nA\. Author et al\. \(2010\) · S2 n\d+ · thème : [^·]+ · résumé : Semantic Scholar\n")
        self.assertIn("*Paper n0 on $\\eta$-forms*. S2 n0 ·", text)   # ni arXiv ni DOI : identifiant Semantic Scholar
        self.assertNotIn("S2 n1 ", text)                                # arXiv suffit

    def test_checks_and_pins_in_text(self):
        data = self.build()
        checks = {"n0": {"notes": [{"kind": "citations", "s2": 4526, "openalex": 1}], "doi": None},
                  "n3": {"notes": [{"kind": "replaced", "old": "10.1/bad", "new": "10.1/good", "why": "invalid"}], "doi": "10.1/good"}}
        self.checking.stop()
        with mock.patch.object(crosscheck, "check", return_value=(checks, False)), \
                mock.patch.object(relatedshare, "fetch_latest", side_effect=self.latest), \
                mock.patch.object(relatedshare, "_from_s2", side_effect=lambda ids, key: {}), \
                mock.patch.object(relatedshare, "_from_openalex", side_effect=lambda dois: {}):
            out = relatedshare.markdown(data, "auto", "fr", pinned=["n39"])
        self.checking.start()
        text = out["text"]
        self.assertEqual(out["flagged"], 2)
        self.assertIn("écart OpenAlex : 4526 citations selon Semantic Scholar, 1 selon OpenAlex", text)
        self.assertIn("arXiv:1001.0003 · DOI 10.1/good ·", text)
        self.assertIn("DOI corrigé : Semantic Scholar donnait 10.1/bad (introuvable sur doi.org), OpenAlex confirme celui-ci", text)
        self.assertIn("### [p40] Paper n39", text)
        self.assertIn("épinglé par le lecteur", text)
        self.assertIn("Les articles épinglés par le lecteur (1) sont inclus d'office.", text)
        self.assertIn("comparé à sa fiche OpenAlex", text)

    def test_english_and_cache(self):
        data = self.build()
        with mock.patch.object(relatedshare, "fetch_latest", side_effect=self.latest), \
                mock.patch.object(relatedshare, "_from_s2", side_effect=lambda ids, key: {}), \
                mock.patch.object(relatedshare, "_from_openalex", side_effect=AssertionError):  # aucun DOI : pas demandé
            first = relatedshare.markdown(data, "auto", "en")
        self.assertIn("# Papers related to \"Localization formula\"", first["text"])
        self.assertIn("(abstract not available)", first["text"])
        with mock.patch.object(relatedshare, "fetch_latest", side_effect=AssertionError), \
                mock.patch.object(relatedshare, "_from_s2", side_effect=AssertionError), \
                mock.patch.object(relatedshare, "_from_openalex", side_effect=AssertionError):
            again = relatedshare.markdown(data, "auto", "en")  # résumés (et absences) gardés : aucune requête
        self.assertEqual(again["text"], first["text"])

    def test_network_down(self):
        data = self.build()
        with mock.patch.object(relatedshare, "fetch_latest", side_effect=OSError), \
                mock.patch.object(relatedshare, "_from_s2", side_effect=OSError):
            out = relatedshare.markdown(data, "auto", "fr")
        self.assertTrue(out["failed"])
        self.assertEqual(out["missing"], 15)
        self.assertEqual(relatedshare._abstracts, {})  # rien de gardé : redemandés la prochaine fois

    def test_openalex_by_doi(self):
        papers = [{"id": "S1", "arxivId": None, "doi": "10.4310/JDG/1090950195"}, {"id": "S2", "arxivId": None, "doi": None}]
        answer = mock.Mock(status_code=200, raise_for_status=lambda: None, json=lambda: {"results": [
            {"doi": "https://doi.org/10.4310/jdg/1090950195", "abstract_inverted_index": {"We": [0], "define": [1], "stability": [3], "a": [2]}}]})
        with mock.patch.object(relatedshare, "_from_s2", side_effect=lambda ids, key: {}), \
                mock.patch("httpx.Client.get", return_value=answer) as get:
            found, failed = relatedshare.abstracts(papers)
        self.assertEqual(found, {"S1": ("We define a stability", "openalex"), "S2": ("", None)})
        self.assertFalse(failed)
        self.assertEqual(get.call_args.kwargs["params"]["filter"], "doi:10.4310/jdg/1090950195")

    def test_library_abstract_first(self):
        with db.connect() as connection:
            connection.execute("INSERT INTO papers (id, arxiv_id, version, title, abstract, in_library) VALUES (?, ?, 1, ?, ?, 1)",
                               ("2611.39671", "2611.39671", "Localization formula", "From the library."))
        found, failed = relatedshare.abstracts([{"id": "arXiv:2611.39671", "arxivId": "2611.39671"}])
        self.assertEqual((found, failed), ({"arXiv:2611.39671": ("From the library.", "library")}, False))

    def test_route(self):
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        self.assertEqual(client.get("/api/related/share?id=2611.39671").status_code, 404)
        related._ensure()
        data = self.build()
        stored = {k: v for k, v in data.items() if k not in ("themes", "builtAt")}
        for n in stored["nodes"]:
            n.pop("theme")
        with db.connect() as connection:
            connection.execute("INSERT INTO related_graphs (arxiv_id, data) VALUES (?, ?)", ("2611.39671", json.dumps(stored)))
        with mock.patch.object(relatedshare, "fetch_latest", side_effect=self.latest), \
                mock.patch.object(relatedshare, "_from_s2", side_effect=lambda ids, key: {}):
            answer = client.get("/api/related/share?id=2611.39671&source=ai&language=en")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["count"], 40)
        self.assertIn("## Selection with abstracts", answer.json()["text"])


if __name__ == "__main__":
    unittest.main()
