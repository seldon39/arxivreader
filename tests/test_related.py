"""Papiers liés : proximité (références communes, co-citations), doublons, mise en cache — Semantic Scholar simulé."""

import pathlib
import tempfile
import threading
import time
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from app import db, main, related
from app.arxiv import Metadata


def paper(pid, title, year=2000, cites=10, arxiv=None):
    return {"paperId": pid, "title": title, "year": year, "citationCount": cites, "externalIds": {"ArXiv": arxiv} if arxiv else {},
            "authors": [{"name": "A. Author"}]}


# l'article cite R1, R2, R3 ; il est cité par C1, C2 ; R1 et R1bis sont deux fiches du même article ;
# S1, cité par trois de ces voisins (R2, C1, C2), est un voisin de second niveau
REFS = [{"citedPaper": paper("R1", "Toeplitz quantization of Kahler manifolds and gl(N)", 1993, 300, "hep-th/9309134")},
        {"citedPaper": paper("R1bis", "Toeplitz quantization of Kahler manifolds anggl(N)", 1993, 200)},
        {"citedPaper": paper("R2", "Bergman kernels", 2004, 150, "math/0404494")},
        {"citedPaper": paper("R3", "Unrelated topic", 1970, 5)}]
CITES = [{"citingPaper": paper("C1", "Berezin-Toeplitz quantization", 2010, 50, "1003.2523")},
         {"citingPaper": paper("C2", "Later work", 2020, 3)}]
BATCH = {"R1": ["X"], "R1bis": ["X"], "R2": ["R1", "S1"], "R3": [], "C1": ["R1", "R2", "R1bis", "S1"], "C2": ["R1", "R2", "C1", "S1"],
         "S1": ["R1", "X"], "C9": ["R1", "R2"]}


class Related(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.calls = []
        self.batches = []

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def fake(self, send):
        """Réponse de Semantic Scholar à la dernière requête notée par le client simulé."""
        url, kind, body = self.client.last
        self.calls.append(url)
        if url.endswith("/references"):
            return mock.Mock(status_code=200, json=lambda: {"data": REFS}, raise_for_status=lambda: None)
        if url.endswith("/citations"):
            return mock.Mock(status_code=200, json=lambda: {"data": CITES}, raise_for_status=lambda: None)
        self.batches.append(body["ids"])
        second = "title" in kind  # fiches complètes (second niveau) ou seulement leurs références
        return mock.Mock(status_code=200, json=lambda: [{**(paper(i, "Second level paper", 1990, 400) if second else {}), "paperId": i,
                                                          "references": [{"paperId": r} for r in BATCH[i]]} for i in body["ids"]],
                         raise_for_status=lambda: None)

    def run_build(self, titles=None, api_key=None):
        test = self

        class Client:
            def __init__(self, *a, **k):
                self.last = None
                test.client = self

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get(self, url, params=None):
                self.last = (url, "get", None)

            def post(self, url, params=None, json=None):
                self.last = (url, params["fields"], json)

        def with_retry(send, **kwargs):
            send()
            return self.fake(send)

        meta = Metadata(arxiv_id="0806.2370", version=1, title="Toeplitz operators on symplectic manifolds", authors=["X. Ma", "G. Marinescu"],
                        abstract="", published="2008-06-14", updated="", categories=[], primary_category="math.DG")
        with mock.patch.object(related.httpx, "Client", Client), mock.patch.object(related, "with_retry", with_retry), \
             mock.patch.object(related, "fetch_metadata", return_value=meta), mock.patch.object(related.time, "sleep"), \
             mock.patch.object(related, "fetch_titles", **({"side_effect": titles} if isinstance(titles, Exception) else {"return_value": titles or {}})) as arxiv:
            self.arxiv = arxiv
            return related.graph("0806.2370", api_key)

    def test_closeness_duplicates_and_cache(self):
        data = self.run_build()
        self.assertEqual(data["origin"]["title"], "Toeplitz operators on symplectic manifolds")
        ids = [n["id"] for n in data["nodes"]]
        self.assertIn("R1", ids)
        self.assertNotIn("R1bis", ids)              # doublon (titre presque identique, même année) : fusionné
        self.assertEqual(ids[0], "C1")              # 3 références communes avec l'article, et cité avec lui par C2
        r2 = next(n for n in data["nodes"] if n["id"] == "R2")
        self.assertEqual((r2["coupling"], r2["cocited"]), (1, 2))  # cite R1 ; cité par C1 et C2
        self.assertTrue(any({a, b} == {"C1", "C2"} for a, b, *_ in data["edges"]))  # C2 cite C1
        self.assertEqual(self.batches[1], ["S1"])   # second niveau : seul S1 est cité par trois voisins (X par deux)
        s1 = next(n for n in data["nodes"] if n["id"] == "S1")
        self.assertEqual((s1["rel"], s1["coupling"], s1["cocited"]), ("second", 1, 2))
        n = len(self.calls)
        again = self.run_build()                    # gardé : pas de nouvelle requête
        self.assertEqual(len(self.calls), n)
        self.assertEqual(again["nodes"][0]["id"], "C1")

    def test_graph_size_depends_on_the_api_key(self):
        # 40 articles sans clé d'API, 100 avec : la limite ne choisit que parmi les candidats déjà téléchargés
        with mock.patch.object(related, "compute", wraps=related.compute) as compute:
            self.run_build()
            self.assertEqual(compute.call_args.args[3], 40)
        with db.connect() as connection:
            connection.execute("DELETE FROM related_graphs")  # sinon : le graphe gardé est rendu tel quel
        with mock.patch.object(related, "compute", wraps=related.compute) as compute:
            data = self.run_build(api_key="une-cle")
            self.assertEqual(compute.call_args.args[3], 100)
        self.assertEqual(data["limit"], 100)
        self.assertEqual((related.limit_for(None), related.limit_for("une-cle")), (40, 100))

    def test_titles_from_arxiv(self):
        # titre abîmé par Semantic Scholar (« anggl(N) ») : repris d'arXiv, avec ses auteurs ; « -- » devient « – »
        data = self.run_build({"hep-th/9309134": ("Toeplitz quantization of Kähler manifolds and $gl(N)$, $N\\to\\infty$ limits",
                                                   ["Martin Bordemann", "Eckhard Meinrenken", "Martin Schlichenmaier"]),
                               "1003.2523": ("Berezin--Toeplitz quantization", ["Martin Schlichenmaier"])})
        self.assertEqual(sorted(self.arxiv.call_args.args[0]), ["1003.2523", "hep-th/9309134", "math/0404494"])  # les articles affichés sur arXiv
        r1 = next(n for n in data["nodes"] if n["id"] == "R1")
        self.assertEqual((r1["title"], r1["authors"][0]), ("Toeplitz quantization of Kähler manifolds and $gl(N)$, $N\\to\\infty$ limits", "Martin Bordemann"))
        self.assertEqual(next(n for n in data["nodes"] if n["id"] == "C1")["title"], "Berezin–Toeplitz quantization")
        self.assertNotIn("R1bis", [n["id"] for n in data["nodes"]])  # toujours reconnu comme doublon (titre TeX d'arXiv)

    def test_titles_arxiv_unreachable(self):
        data = self.run_build(OSError("hors ligne"))  # titres de Semantic Scholar, graphe non gardé
        self.assertEqual(next(n for n in data["nodes"] if n["id"] == "R1")["title"], "Toeplitz quantization of Kahler manifolds and gl(N)")
        self.assertIsNone(data["builtAt"])
        self.assertIsNone(related._cached("0806.2370"))

    def openalex_build(self, unknown=False, found=("10.48550/arxiv.hep-th/9309134", "10.1/r2"), citing=("10.1/c9",), error=None):
        """Semantic Scholar sans références (ou sans l'article : `unknown`) ; OpenAlex en donne deux, par DOI, et un
        article qui le cite."""
        saved = lambda send: Related.fake(self, send)  # noqa: E731 — le Semantic Scholar simulé d'origine, même après un appel

        def fake(send):
            url, kind, body = self.client.last
            if url.endswith("/references") or unknown and url.endswith("/citations"):
                self.calls.append(url)
                return mock.Mock(status_code=404, json=lambda: {}) if unknown else \
                    mock.Mock(status_code=200, json=lambda: {"data": []}, raise_for_status=lambda: None)
            if body and any(i.startswith(("ARXIV:", "DOI:")) for i in body["ids"]):
                self.calls.append(url)
                self.batches.append(body["ids"])
                known = {"ARXIV:hep-th/9309134": paper("R1", "Toeplitz quantization of Kahler manifolds and gl(N)", 1993, 300, "hep-th/9309134"),
                         "DOI:10.1/r2": paper("R2", "Bergman kernels", 2004, 150, "math/0404494"),
                         "DOI:10.1/c9": paper("C9", "A later citing work", 2027, 0)}
                return mock.Mock(status_code=200, json=lambda: [known.get(i) for i in body["ids"]], raise_for_status=lambda: None)
            return saved(send)
        self.fake = fake
        answer = (lambda dois, citing=False, sleep=None, cited_by=citing: {"refs": list(found), "cites": list(cited_by) if citing else []})
        with mock.patch("app.crosscheck.links", side_effect=error or answer) as asked:
            data = self.run_build()
        return data, asked

    def test_references_from_openalex_when_semantic_scholar_has_none(self):
        data, asked = self.openalex_build()
        self.assertEqual(asked.call_args.args[0][0], "10.48550/arxiv.0806.2370")  # DOI d'arXiv de l'article
        self.assertFalse(asked.call_args.kwargs.get("citing"))  # connu : citations de Semantic Scholar
        self.assertIs(asked.call_args.kwargs.get("sleep"), related._wait)  # attente annulable
        self.assertEqual(self.batches[0], ["ARXIV:hep-th/9309134", "DOI:10.1/r2"])
        self.assertEqual(data["origin"]["refsFrom"], "openalex")
        self.assertNotIn("s2Unknown", data["origin"])
        ids = {n["id"] for n in data["nodes"]}
        self.assertTrue({"R1", "C1"} <= ids)  # références d'OpenAlex, citations de Semantic Scholar

    def test_paper_unknown_to_semantic_scholar(self):
        data, asked = self.openalex_build(unknown=True)
        self.assertTrue(asked.call_args.kwargs.get("citing"))
        self.assertEqual((data["origin"]["refsFrom"], data["origin"]["s2Unknown"]), ("openalex", True))
        self.assertFalse(any(url.endswith("/citations") for url in self.calls))  # inconnu : pas de citations à demander
        self.assertIn(["DOI:10.1/c9"], self.batches)  # citations d'OpenAlex, retrouvées chez Semantic Scholar
        self.assertEqual(data["origin"]["citations"], 1)
        self.assertEqual(next(n for n in data["nodes"] if n["id"] == "C9")["rel"], "cite")  # cite R1 et R2, comme l'article
        with db.connect() as connection:
            connection.execute("DELETE FROM related_graphs")
        data, _ = self.openalex_build(unknown=True, found=())  # citations seules : graphe quand même
        self.assertEqual((data["origin"]["citations"], data["origin"].get("refsFrom")), (1, None))
        with db.connect() as connection:
            connection.execute("DELETE FROM related_graphs")
        with self.assertRaises(related.RelatedError):
            self.openalex_build(unknown=True, found=(), citing=())  # ni l'un ni l'autre : « inconnu »

    def test_openalex_refusing_or_down(self):
        refused = httpx.HTTPStatusError("429", request=httpx.Request("GET", "https://api.openalex.org/works"),
                                        response=httpx.Response(429))
        with self.assertRaises(related.RelatedError) as caught:  # inconnu de Semantic Scholar : l'erreur d'OpenAlex, pas « inconnu »
            self.openalex_build(unknown=True, error=refused)
        self.assertEqual(str(caught.exception), "openalex-rate-limited")
        with self.assertRaises(related.RelatedError) as caught:
            self.openalex_build(unknown=True, error=httpx.ConnectError("down"))
        self.assertEqual(str(caught.exception), "openalex-unavailable")
        # connu sans références : graphe des citations seules, l'échec dit sur la page, graphe pas gardé (à reconstruire)
        data, _ = self.openalex_build(error=refused)
        self.assertEqual(data["origin"]["openalexFailed"], "openalex-rate-limited")
        self.assertIsNone(data["builtAt"])
        self.assertIsNone(related._cached("0806.2370"))

    def test_refused_key(self):
        """Clé Semantic Scholar refusée (401, 403) : la page le dit, pas « vérifiez la connexion » ; sans clé, indisponible."""
        import re
        for status, key, code in [(403, "expired", "bad-key"), (401, "typo", "bad-key"), (403, None, "unavailable")]:
            client = mock.Mock()
            client.get.return_value = client.post.return_value = httpx.Response(status, request=httpx.Request("GET", "https://s2"))
            with mock.patch.object(related.s2, "pace"), mock.patch.object(related, "_wait"):
                for call in (lambda: related._get(client, "u", key), lambda: related._batch(client, ["a"], "title", key, "second")):
                    with self.assertRaises(related.RelatedError) as caught:
                        call()
                    self.assertEqual(str(caught.exception), code)
        texts = (pathlib.Path(__file__).resolve().parent.parent / "static" / "js" / "i18n.js").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r'"related\.error\.bad-key": "', texts)), 2)  # français et anglais

    def test_short_batch_answer(self):
        # Semantic Scholar rend moins de fiches que demandé, ou une fiche nulle : candidats sans références, pas d'erreur
        saved = self.fake
        def fake(send):
            answer = saved(send)
            if "/batch" in self.client.last[0]:
                full = answer.json()
                return mock.Mock(status_code=200, json=lambda: [None, *full[1:3]], raise_for_status=lambda: None)
            return answer
        self.fake = fake
        data = self.run_build()
        self.assertTrue(data["nodes"])

    def test_library_marks_on_side_lists(self):
        with db.connect() as connection:
            connection.execute("INSERT INTO papers (id, arxiv_id, title, in_library) VALUES ('p1', '1003.2523', 'X', 1)")
        data = related.annotate({"origin": {"arxivId": "0806.2370"}, "nodes": [], "prior": [{"arxivId": "1003.2523"}], "derivative": [{"arxivId": None}]})
        self.assertEqual((data["prior"][0]["libraryId"], data["derivative"][0]["libraryId"]), ("p1", None))

    def test_old_format_rebuilt(self):
        related._ensure()
        with db.connect() as connection:  # graphe gardé par la version 1.6.0 (sans travaux antérieurs ni dérivés)
            connection.execute("INSERT INTO related_graphs (arxiv_id, data) VALUES (?, ?)", ("0806.2370", '{"origin": {}, "nodes": [], "edges": []}'))
        self.assertEqual(self.run_build()["format"], related.FORMAT)

    def follow(self, client, view):
        """Construction suivie comme le fait la page, jusqu'à sa fin."""
        for _ in range(200):
            if view["state"] != "building":
                return view
            time.sleep(0.02)
            view = client.get("/api/related/status", params={"id": view["id"]}).json()
        self.fail("construction sans fin")

    def test_route(self):
        # la requête n'attend pas la construction : elle la lance, la page la suit
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        self.assertEqual(client.post("/api/related", json={"query": "pas un identifiant"}).status_code, 400)
        with mock.patch.object(related, "graph", side_effect=related.RelatedError("rate-limited")):
            view = client.post("/api/related", json={"query": "arXiv:0806.2370"}).json()
            self.assertEqual(view["id"], "0806.2370")
            view = self.follow(client, view)
        self.assertEqual((view["state"], view["code"]), ("error", "rate-limited"))
        with mock.patch.object(related, "graph", return_value={"origin": {"arxivId": "0806.2370"}, "nodes": [], "builtAt": None}):
            view = self.follow(client, client.post("/api/related", json={"query": "0806.2370", "refresh": True}).json())
        self.assertEqual(view["state"], "done")
        self.assertIsNone(view["graph"]["origin"]["libraryId"])  # marqué pour la page

    def test_kept_only_and_busy(self):
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        # retour sur la page : marques remises à jour, aucune construction lancée pour un graphe plus gardé
        with mock.patch.object(related, "graph") as graph:
            view = client.post("/api/related", json={"query": "0806.2370", "kept": True}).json()
        self.assertEqual(view["state"], "none")
        graph.assert_not_called()
        # trop de constructions en cours : la page dit « un autre graphe… » au lieu d'empiler des fils
        gate = threading.Event()
        with mock.patch.object(related, "graph", side_effect=lambda *a: gate.wait(2) and {"origin": {}, "nodes": []}):
            states = [client.post("/api/related", json={"query": q, "refresh": True}).json()
                      for q in ("1001.0001", "1001.0002", "1001.0003", "1001.0004")]
            gate.set()
        self.assertEqual([s["state"] for s in states], ["building"] * 3 + ["error"])
        self.assertEqual(states[3]["code"], "busy")

    def test_cancel(self):
        # annulée : aussitôt pour la page ; le fil s'arrête à son prochain point de contrôle, rien n'est gardé
        reached, stopped = threading.Event(), threading.Event()
        def slow(*args):
            reached.set()
            try:
                for _ in range(500):
                    related._wait(0.01)
                    related._step("neighbours", 1, 3)
            except related.Cancelled:
                stopped.set()
                raise
            return {"origin": {}, "nodes": []}
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        with mock.patch.object(related, "graph", side_effect=slow):
            view = client.post("/api/related", json={"query": "0806.2370", "refresh": True}).json()
            self.assertTrue(reached.wait(2))
            self.assertEqual(client.post("/api/related/cancel", json={"id": "0806.2370"}).json()["state"], "cancelled")
            self.assertTrue(stopped.wait(2))
        self.assertEqual(client.get("/api/related/status", params={"id": view["id"]}).json()["state"], "cancelled")
        self.assertIsNone(related._cached("0806.2370"))


class SideLists(unittest.TestCase):
    """Proximité rapportée à la taille des listes ; travaux antérieurs (cités par le graphe) et dérivés (le citent)."""

    setUp, tearDown = Related.setUp, Related.tearDown  # base temporaire : related.graph lit et crée ses tables

    def test_prior_and_derivative(self):
        def p(i, rel, cites, year):
            return {"id": i, "arxivId": None, "doi": None, "title": f"Paper about topic {i}", "year": year, "citations": cites, "authors": ["A. B"], "rel": rel}
        origin = {"id": "arXiv:1", "arxivId": "1", "doi": None, "title": "Origin", "year": 2001, "citations": 3, "authors": [], "refs": ["A", "B", "K"]}
        candidates = {"A": p("A", "ref", 50, 1990), "B": p("B", "ref", 20, 1995), "K": p("K", "ref", 1000, 1970),
                      "C": p("C", "cite", 5, 2005), "D": p("D", "cite", 5, 2006), "E": p("E", "cite", 2, 2010)}
        refs = {"A": ["K"], "B": ["K", "A"], "K": [], "C": ["A", "B", "K"], "D": ["A", "B", "K", "C"], "E": ["C", "D"]}
        with mock.patch.object(related, "NODES", 3):
            data = related.compute(origin, candidates, refs)
        self.assertEqual([n["id"] for n in data["nodes"]], ["C", "B", "D"])
        self.assertEqual([(x["id"], sorted(x["links"])) for x in data["prior"]], [("K", ["B", "C", "D", "origin"]), ("A", ["B", "C", "D", "origin"])])
        self.assertEqual([(x["id"], sorted(x["links"])) for x in data["derivative"]], [("E", ["C", "D", "origin"])])
        self.assertNotIn("refs", data["origin"])

    def test_limit_chooses_among_downloaded_candidates(self):
        def p(i):
            return {"id": f"P{i:03d}", "arxivId": None, "doi": None, "title": f"Paper about topic {i}", "year": 2000, "citations": 100 - i % 50, "authors": ["A. B"], "rel": "ref"}
        origin = {"id": "arXiv:1", "arxivId": "1", "doi": None, "title": "Origin", "year": 2001, "citations": 3, "authors": [], "refs": []}
        candidates = {f"P{i:03d}": p(i) for i in range(130)}
        refs = {key: [] for key in candidates}
        self.assertEqual(len(related.compute(origin, dict(candidates), refs)["nodes"]), related.NODES)
        data = related.compute(origin, dict(candidates), refs, related.NODES_KEYED)
        self.assertEqual((len(data["nodes"]), data["limit"]), (100, 100))
        self.assertLessEqual(len(data["prior"]), related.SIDE_KEYED)

    def test_kept_graph_too_small_for_a_new_key_is_rebuilt(self):
        """Graphe gardé à 40 articles (sans clé) : avec une clé, il est reconstruit à 100 ; sauf s'il n'avait pas atteint
        40 (pas d'autres candidats) ou qu'on ne demande que le graphe gardé (kept)."""
        full = {"nodes": [{"id": str(i)} for i in range(40)]}
        self.assertTrue(related._enough(full, None))
        self.assertFalse(related._enough(full, "key"))  # ancien graphe, sans « limit » : 40
        self.assertFalse(related._enough({**full, "limit": 40}, "key"))
        self.assertTrue(related._enough({**full, "limit": 100}, "key"))
        self.assertTrue(related._enough({"nodes": full["nodes"][:30], "limit": 40}, "key"))
        # gardé il y a longtemps : rien de construit depuis la demande (`since`)
        with mock.patch.object(related, "_cached", side_effect=lambda arxiv_id, since=None: None if since else {**full, "builtAt": "x"}):
            self.assertEqual(related.start("0806.2370", "key", kept=True)["state"], "done")
            with mock.patch.object(related, "build", return_value={**full, "limit": 100, "nodes": []}) as build:
                related.graph("0806.2370", "key")
                build.assert_called_once()
                build.reset_mock()
                related.graph("0806.2370", None)
                build.assert_not_called()

    def test_kept_graph_shown_when_growing_it_fails(self):
        """Clé ajoutée, mais Semantic Scholar en panne (ou résultat incomplet) : le graphe gardé de 40 plutôt qu'une erreur."""
        small = {"nodes": [{"id": str(i)} for i in range(40)], "limit": 40, "builtAt": "x"}
        with mock.patch.object(related, "_cached", side_effect=lambda arxiv_id, since=None: None if since else small):
            with mock.patch.object(related, "build", side_effect=httpx.ConnectError("down")):
                self.assertIs(related.graph("0806.2370", "key"), small)
            with mock.patch.object(related, "build", return_value={"nodes": [{"id": "1"}], "degraded": True}):
                self.assertIs(related.graph("0806.2370", "key"), small)
            with mock.patch.object(related, "build", side_effect=httpx.ConnectError("down")):  # « Reconstruire » : l'erreur
                with self.assertRaises(httpx.HTTPError):
                    related.graph("0806.2370", "key", refresh=True)

    def test_all_links_kept_strongest_drawn(self):
        # tous les liens sont rendus ; chaque article en a au moins quatre dessinés d'emblée (ses plus forts), pas tous
        def p(i, rel):
            return {"id": i, "arxivId": None, "doi": None, "title": f"Paper about topic {i}", "year": 2000, "citations": 5, "authors": ["A. B"], "rel": rel}
        ids = "ABCDEFG"
        origin = {"id": "arXiv:1", "arxivId": "1", "doi": None, "title": "Origin", "year": 2001, "citations": 3, "authors": [], "refs": ["R1", "R2", "R3"]}
        shared = [f"S{k}" for k in range(9)]
        refs = {"A": ["R1", "R2", "R3", *shared], "B": ["R1", *shared[:8]], "C": ["R1", *shared[:7]], "D": ["R1", *shared[:6]],
                "E": ["R1", *shared[:5]], "F": ["R1", *shared[:3]], "G": ["R2"]}
        with mock.patch.object(related, "NODES", 7):
            data = related.compute(origin, {i: p(i, "ref") for i in ids}, refs)
        a_links = {(a if b == "A" else b) for a, b, *_ in data["edges"] if "A" in (a, b)}
        self.assertEqual(a_links, {"B", "C", "D", "E", "F"})
        for node in "ABCDEF":
            self.assertGreaterEqual(sum(drawn for a, b, _, drawn in data["edges"] if node in (a, b)), 4)
        self.assertTrue(any(not drawn for *_, drawn in data["edges"]))  # gardé mais pas dessiné d'emblée


class Merge(unittest.TestCase):
    """Doublons regroupés : les citations faites à une fiche écartée comptent pour celle gardée."""

    def test_citations_of_a_duplicate_count(self):
        def p(i, rel, title, arxiv=None):
            return {"id": i, "arxivId": arxiv, "doi": None, "title": title, "year": 1993, "citations": 10, "authors": ["M. Bordemann"], "rel": rel}
        origin = {"id": "arXiv:1", "arxivId": "1", "doi": None, "title": "Origin paper about something", "year": 2008, "citations": 2,
                  "authors": [], "refs": ["B", "Bdup"]}
        candidates = {"B": p("B", "ref", "Toeplitz quantization of Kahler manifolds and gl(N)", "hep-th/9309134"),
                      "Bdup": p("Bdup", "second", "Toeplitz quantization of Kahler manifolds anggl(N)"),
                      "C": p("C", "cite", "A paper citing the origin and the duplicate"), "D": p("D", "cite", "Another paper citing the origin")}
        refs = {"B": [], "Bdup": [], "C": ["Bdup"], "D": ["B", "Bdup"]}
        data = related.compute(origin, candidates, refs)
        b = next(n for n in data["nodes"] if n["id"] == "B")
        self.assertEqual((b["cocited"], b["rel"]), (2, "ref"))  # C cite la fiche écartée, D les deux : comptés une fois chacun
        self.assertNotIn("Bdup", [n["id"] for n in data["nodes"]])


class Duplicates(unittest.TestCase):
    """Deux fiches du même article sont fusionnées, mais pas les parties I et II d'un article."""

    def test_same(self):
        a = {"title": "Toeplitz operators on symplectic manifolds I", "year": 2008, "arxivId": None, "doi": None}
        self.assertFalse(related._same(a, {**a, "title": "Toeplitz operators on symplectic manifolds II"}))
        self.assertFalse(related._same({**a, "title": "Bergman kernels on singular spaces, part 1"}, {**a, "title": "Bergman kernels on singular spaces, part 2"}))
        self.assertTrue(related._same({**a, "title": "Toeplitz quantization of Kahler manifolds and gl(N)"},
                                      {**a, "title": "Toeplitz quantization of Kahler manifolds anggl(N)"}))
        self.assertFalse(related._same({**a, "arxivId": "0801.0001"}, {**a, "arxivId": "0801.0002"}))
        self.assertFalse(related._same({**a, "title": "Toeplitz operators on symplectic manifolds"}, {**a, "title": "Toeplitz operators on symplectic manifolds: part II"}))
        self.assertFalse(related._same({**a, "title": "Quantization of Kähler manifolds. III"}, {**a, "title": "Quantization of Kähler manifolds. IV"}))
        # même titre suivi d'un complément, ou numéro qui n'en est pas un (« N ! 1 », mal lu)
        book = {**a, "authors": ["L. Boutet de Monvel", "V. Guillemin"], "year": 1981}
        self.assertTrue(related._same({**book, "title": "The Spectral Theory of Toeplitz Operators."},
                                      {**book, "title": "The Spectral Theory of Toeplitz Operators. (AM-99), Volume 99"}))
        # pas des doublons : autre dimension ou autre groupe, parties en minuscules, erratum, titres courts ou réduits à rien,
        # même titre d'autres auteurs
        for x, y in (("The 2-dimensional Ising model and its phases", "The 3-dimensional Ising model and its phases"),
                     ("Gauge theories with gauge group SU(2) on the lattice", "Gauge theories with gauge group SU(3) on the lattice"),
                     ("Bergman kernels on singular spaces, part ii", "Bergman kernels on singular spaces, part iii"),
                     ("Bergman kernels on singular spaces: erratum", "Bergman kernels on singular spaces"),
                     ("Preface", "Preface"), ("Формула следа для магнитного лапласиана", "Квантование по Березину")):
            self.assertFalse(related._same({**a, "title": x}, {**a, "title": y}), (x, y))
        self.assertFalse(related._same({**a, "title": "Introduction to Berezin-Toeplitz quantization", "authors": ["X. Ma"]},
                                       {**a, "title": "Introduction to Berezin-Toeplitz quantization", "authors": ["Other Person"]}))
        self.assertTrue(related._same({**a, "title": "Toeplitz quantization of Kähler manifolds and $gl(N)$, $N\\to\\infty$ limits"},
                                      {**a, "title": "Toeplitz quantization of Kähler manifolds anggl(N), N→∞ limits"}))
        self.assertTrue(related._same({**a, "title": "Toeplitz quantization of Kähler manifolds anggl(N), N→∞ limits"},
                                      {**a, "title": "Toeplitz Quantization of K Ahler Manifolds and Gl(n), N ! 1 Limits"}))
        # titre abrégé d'une première version, sur une fiche sans identifiant (Semantic Scholar, 1405.0401)
        full = {"title": "Convexity of the K-energy on the space of Kahler metrics and uniqueness of extremal metrics", "year": 2014,
                "arxivId": "1405.0401", "doi": "10.1090/JAMS/880", "authors": ["Robert J. Berman", "Bo Berndtsson"]}
        first = {"title": 'Convexity of the K-energy on the space of K\\"ahler metrics', "year": 2014, "arxivId": None, "doi": None,
                 "authors": ["R. Berman", "B. Berndtsson"]}
        self.assertTrue(related._same(full, first))
        self.assertTrue(related._same({**full, "title": 'Convexity of the K-energy on the space of K\\"{a}hler metrics and uniqueness'}, first))
        self.assertFalse(related._same(full, {**first, "doi": "10.1000/other"}))       # deux fiches avec identifiants : non
        self.assertFalse(related._same(full, {**first, "authors": ["X. Other"]}))       # autres auteurs
        self.assertFalse(related._same(full, {**first, "year": 2015}))                  # autre année
        self.assertFalse(related._same(full, {**first, "title": "Convexity of the K-energy"}))  # trop court (moins de 60 %)
        for rest in (": erratum", ", part II", " II", " 2", " and its corrigendum"):
            self.assertFalse(related._same({**first, "title": "Convexity of the K-energy on the space of Kahler metrics" + rest,
                                            "arxivId": "1405.0401"}, first), rest)
        # l'article lui-même (identifiants retirés pour la comparaison) : seulement contre une fiche sans identifiant
        me = {**full, "doi": None}
        self.assertTrue(related._same({**first, "arxivId": None, "doi": None}, me, ghost=related._ghost(first)))
        cited = {**first, "doi": "10.1000/companion"}
        self.assertFalse(related._same({**cited, "arxivId": None, "doi": None}, me, ghost=related._ghost(cited)))
        self.assertEqual(related.normalize("math.DG/0404494"), "math/0404494")
        self.assertEqual(related.normalize("0806.2370"), "0806.2370")


class MergeByIdentifier(unittest.TestCase):
    """Doublons reconnus par leur DOI (casse ignorée) ou leur identifiant arXiv avant le calcul, même d'une année à l'autre."""

    def entry(self, pid, title, year, doi=None, arxiv=None, cites=10, authors=("H. Leschke", "A. V. Sobolev")):
        return {"id": pid, "title": title, "year": year, "doi": doi, "arxivId": arxiv, "citations": cites, "authors": list(authors),
                "rel": "second"}

    def test_merge(self):
        origin = {"id": "arXiv:1803.03149", "arxivId": "1803.03149", "doi": "10.1/origin", "title": "Entanglement entropy", "year": 2018,
                  "authors": ["H. Leschke"], "refs": [], "citations": 0}
        c = {"a": self.entry("a", "Wiener–Hopf Operators in Higher Dimensions: The Widom Conjecture", 2014, doi="10.1007/S00020-014-2185-2"),
             "b": self.entry("b", "Wiener-Hopf operators in higher dimensions: the Widom conjecture", 2013, doi="10.1007/s00020-014-2185-2"),
             # même DOI, titre changé à la publication, mêmes auteurs : fusionnés
             "c": self.entry("c", "Rotating trapped fermions in two dimensions and the complex Ginibre ensemble", 2019,
                             doi="10.1103/physreva.99.021602", authors=("B. Lacroix-A-Chez-Toine", "S. N. Majumdar", "G. Schehr")),
             "d": self.entry("d", "Entanglement entropy and full counting statistics for 2d-rotating trapped fermions", 2018,
                             doi="10.1103/PhysRevA.99.021602", authors=("Bertrand Lacroix-A-Chez-Toine", "Satya N. Majumdar", "Grégory Schehr")),
             # même DOI donné par erreur à un autre article (un auteur en commun, titre différent) : pas fusionnés
             "h": self.entry("h", "Spatio-temporal fluctuations in the passive and active Riesz gas", 2025,
                             doi="10.1007/s10955-025-03429-6", authors=("S. Kethepalli", "G. Schehr")),
             "i": self.entry("i", "Cumulants and large deviations for the linear statistics of the trapped Riesz gas", 2025,
                             doi="10.1007/S10955-025-03429-6", authors=("P. Le Doussal", "G. Schehr")),
             "e": self.entry("e", "Products of independent elliptic random matrices", 2014, arxiv="1403.6080"),
             "f": self.entry("f", "Products of Independent Elliptic Random Matrices", 2015, arxiv="1403.6080"),
             "g": self.entry("g", "Entanglement entropy", 2019, doi="10.1/ORIGIN", authors=("H. Leschke",))}
        kept, refs, _ = related._merge(origin, c, {k: ["X"] for k in c})
        self.assertEqual(len([k for k in ("a", "b") if k in kept]), 1)
        self.assertEqual(len([k for k in ("c", "d") if k in kept]), 1)
        self.assertIn("h", kept)
        self.assertIn("i", kept)
        self.assertEqual(len([k for k in ("e", "f") if k in kept]), 1)
        self.assertNotIn("g", kept)  # l'article lui-même, d'après son DOI

    def test_parts_with_two_arxiv_ids_and_the_cite_relation(self):
        """Même DOI donné à « part I » et « part II » (deux identifiants arXiv) : deux articles, même pour l'article
        lui-même ; deux fiches d'un article, l'une citée par lui, l'autre le citant : la fiche gardée le cite."""
        origin = {"id": "arXiv:1501.00001", "arxivId": "1501.00001", "doi": "10.1/x", "title": "Homogenization of the Foo equation, part I",
                  "year": 2015, "authors": ["H. Leschke", "A. V. Sobolev"], "refs": ["r"], "citations": 0}
        c = {"b": self.entry("b", "Homogenization of the Foo equation, part II", 2015, doi="10.1/X", arxiv="1502.00002"),
             "c": self.entry("c", "Homogenization of the Foo equation, part III", 2016, doi="10.1/y", arxiv="1601.00003"),
             "d": self.entry("d", "Homogenization of the Foo equation, part IV", 2016, doi="10.1/Y", arxiv="1602.00004"),
             "r": {**self.entry("r", "Spectral asymptotics of a reference", 2010, arxiv="1001.00001", cites=50), "rel": "ref"},
             "s": {**self.entry("s", "Spectral asymptotics of a reference", 2010), "rel": "cite"}}
        kept, _, _ = related._merge(origin, c, {k: [] for k in c})
        self.assertTrue({"b", "c", "d"} <= set(kept))
        self.assertEqual(kept["r"]["rel"], "cite")
        self.assertNotIn("s", kept)

    def test_author_ids_after_arxiv_names(self):
        paper = {"authors": ["Wei Zhang", "Ming Li", "Соболев"], "authorIds": ["1", "2", "3"]}
        self.assertEqual(related._ids_for(paper, ["W. Zhang", "Ming Li", "A. Sobolev"]), ["1", "2", None])
        self.assertEqual(related._ids_for(paper, ["Ming Li", "Wei Zhang"]), [None, None])  # autre ordre
        self.assertEqual(related._ids_for({"authors": ["A"], "authorIds": []}, ["A"]), [None])
        self.assertEqual(related._ids_for({"authors": ["王伟"], "authorIds": ["1"]}, ["张三"]), [None])  # autre alphabet

    def test_unify_authors(self):
        papers = [{"authors": ["Александр Владимирович Соболев", "H. Leschke"], "authorIds": ["7", "8"]},
                  {"authors": ["A. Sobolev"], "authorIds": ["7"]},
                  {"authors": ["Alexander V. Sobolev"], "authorIds": ["7"]},
                  {"authors": ["孙 伟", "Somebody"], "authorIds": ["9", None]}]
        related._unify_authors(papers)
        self.assertEqual([p["authors"] for p in papers], [["Alexander V. Sobolev", "H. Leschke"], ["Alexander V. Sobolev"],
                                                          ["Alexander V. Sobolev"], ["孙 伟", "Somebody"]])
        self.assertTrue(related._latin("Łukasz Błocki"))
        self.assertFalse(related._latin("Юрий Кордюков"))

    def test_paper_keeps_author_ids(self):
        raw = {"paperId": "P", "title": "T", "year": 2000, "citationCount": 1, "externalIds": {},
               "authors": [{"authorId": "7", "name": "A. Sobolev"}, {"authorId": None, "name": ""}, {"name": "B. X"}]}
        self.assertEqual((related._paper(raw)["authors"], related._paper(raw)["authorIds"]), (["A. Sobolev", "B. X"], ["7", None]))


class ArxivTitles(unittest.TestCase):
    """Titres d'arXiv : identifiants anciens et nouveaux, version retirée, entrées d'erreur ignorées."""

    def test_parse(self):
        from app import arxiv
        feed = """<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>http://arxiv.org/abs/hep-th/9309134v1</id><title>Toeplitz quantization
            of K\u00e4hler manifolds</title><author><name>Martin Bordemann</name></author></entry>
          <entry><id>http://arxiv.org/abs/1003.2523v3</id><title>A review</title><author><name>M. S.</name></author></entry>
          <entry><id>http://arxiv.org/api/errors#incorrect_id_format_for_x</id><title>Error</title></entry>
        </feed>""".replace("\\u00e4", "ä")
        client = mock.MagicMock()
        client.__enter__.return_value.get.return_value = mock.Mock(status_code=200, text=feed, raise_for_status=lambda: None)
        with mock.patch.object(arxiv, "_client", return_value=client), mock.patch.object(arxiv.time, "sleep"):
            found = arxiv.fetch_titles(["hep-th/9309134", "1003.2523", "x"])
        self.assertEqual(found, {"hep-th/9309134": ("Toeplitz quantization of Kähler manifolds", ["Martin Bordemann"]), "1003.2523": ("A review", ["M. S."])})


if __name__ == "__main__":
    unittest.main()
