"""Contrôle des fiches de Semantic Scholar sur OpenAlex (« Copier pour une IA ») — OpenAlex et doi.org simulés."""

import unittest
from unittest import mock

from app import crosscheck


def paper(pid, title, year, cites, doi=None, arxiv=None, authors=("M. L. Mehta",)):
    return {"id": pid, "title": title, "year": year, "citations": cites, "doi": doi, "arxivId": arxiv, "authors": list(authors)}


def work(doi, title, year, cites, authors=("M. L. Mehta",), abstract=None):
    return {"doi": f"https://doi.org/{doi}", "display_name": title, "publication_year": year, "cited_by_count": cites,
            "authorships": [{"author": {"display_name": a}} for a in authors],
            "abstract_inverted_index": {w: [i] for i, w in enumerate(abstract.split())} if abstract else None}


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise crosscheck.httpx.HTTPStatusError("error", request=None, response=None)


class Check(unittest.TestCase):
    def setUp(self):
        crosscheck._reset()
        self.records, self.searched, self.handles = {}, {}, {}
        self.calls = []
        patcher = mock.patch("httpx.Client.get", side_effect=self.get)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(crosscheck._reset)

    def get(self, url, params=None, **_):
        self.calls.append((url, params))
        if url.startswith(crosscheck.HANDLES):
            doi = url[len(crosscheck.HANDLES):]
            return Response({"responseCode": 1} if self.handles.get(doi) else {"responseCode": 100}, 200 if self.handles.get(doi) else 404)
        if "search" in params:
            return Response({"results": self.searched.get(params["search"], [])})
        dois = params["filter"].removeprefix("doi:").split("|")
        return Response({"results": [self.records[d] for d in dois if d in self.records]})

    def test_citations_far_apart_are_reported(self):
        self.records["10.1/a"] = work("10.1/a", "Random Matrices", 1991, 1)
        found, failed = crosscheck.check([paper("A", "Random Matrices", 1991, 4526, doi="10.1/A")])
        self.assertFalse(failed)
        self.assertEqual(found["A"]["notes"], [{"kind": "citations", "s2": 4526, "openalex": 1}])
        self.assertEqual(found["A"]["doi"], "10.1/A")  # signalé, pas corrigé

    def test_close_values_and_unknown_papers_are_quiet(self):
        self.records["10.1/a"] = work("10.1/a", "Random Matrices", 1992, 140)
        found, _ = crosscheck.check([paper("A", "Random Matrices", 1991, 120, doi="10.1/a"), paper("B", "No identifier", 2000, 5)])
        self.assertEqual(found, {})
        self.assertEqual(len(self.calls), 1)  # un lot ; l'article sans DOI ni arXiv n'est pas demandé

    def test_year_and_authors(self):
        self.records["10.1/a"] = work("10.1/a", "Random Matrices", 2004, 100, authors=("M. L. Mehta", "X. Other"))
        found, _ = crosscheck.check([paper("A", "Random Matrices", 1967, 100, doi="10.1/a")])
        self.assertEqual([n["kind"] for n in found["A"]["notes"]], ["year", "authors"])

    def test_doi_of_another_work_is_replaced_only_when_confirmed(self):
        # DOI d'un article d'encyclopédie d'un autre auteur, donné au livre de Mehta par Semantic Scholar
        self.records["10.1002/047134608x.w2447"] = work("10.1002/047134608x.w2447", "Random Matrices", 1999, 1, authors=("Someone Else",))
        self.searched["Random Matrices"] = [work("10.1016/s0079-8169(04)80088-6", "Random Matrices", 2004, 9000)]
        found, _ = crosscheck.check([paper("A", "Random Matrices", 2004, 4526, doi="10.1002/047134608X.w2447")])
        self.assertEqual(found["A"]["doi"], "10.1016/s0079-8169(04)80088-6")
        self.assertEqual(found["A"]["notes"][0], {"kind": "replaced", "old": "10.1002/047134608X.w2447",
                                                   "new": "10.1016/s0079-8169(04)80088-6", "why": "other-work"})
        crosscheck._reset()
        self.searched.clear()  # rien de confirmé : DOI gardé, signalé
        found, _ = crosscheck.check([paper("A", "Random Matrices", 2004, 4526, doi="10.1002/047134608X.w2447")])
        self.assertEqual(found["A"]["doi"], "10.1002/047134608X.w2447")
        self.assertEqual(found["A"]["notes"], [{"kind": "other-work", "title": "Random Matrices"}])

    def test_published_title_preprint_year_and_other_alphabets(self):
        # titre changé à la publication (mêmes auteurs), prépublication d'arXiv de 2018 publiée en 2019 : rien à dire
        self.records["10.1103/physreva.99.021602"] = work("10.1103/physreva.99.021602", "Rotating trapped fermions in two dimensions",
                                                          2019, 40, authors=("Bertrand Lacroix-A-Chez-Toine", "Satya N. Majumdar", "Grégory Schehr"))
        # auteur en cyrillique chez Semantic Scholar, en latin chez OpenAlex : les titres décident
        self.records["10.1007/s00020-014-2185-2"] = work("10.1007/s00020-014-2185-2", "Wiener–Hopf Operators in Higher Dimensions",
                                                         2014, 30, authors=("Alexander V. Sobolev",))
        # un auteur en commun, autre titre : une autre œuvre
        self.records["10.1007/s10955-025-03429-6"] = work("10.1007/s10955-025-03429-6", "Cumulants and Large Deviations for the Riesz Gas",
                                                          2025, 3, authors=("Pierre Le Doussal", "Grégory Schehr"))
        found, _ = crosscheck.check([
            paper("A", "Entanglement entropy and full counting statistics for 2d-rotating trapped fermions", 2018, 40,
                  doi="10.1103/PhysRevA.99.021602", arxiv="1809.05835", authors=("B. Lacroix-A-Chez-Toine", "S. N. Majumdar", "G. Schehr")),
            paper("B", "Wiener-Hopf operators in higher dimensions", 2014, 30, doi="10.1007/s00020-014-2185-2",
                  authors=("Александр Владимирович Соболев",)),
            paper("C", "Spatio-temporal fluctuations in the passive and active Riesz gas", 2025, 2, doi="10.1007/s10955-025-03429-6",
                  authors=("S. Kethepalli", "G. Schehr"))])
        self.assertEqual(list(found), ["C"])
        self.assertEqual(found["C"]["notes"][0]["kind"], "other-work")
        # sans identifiant arXiv, deux ans d'écart restent signalés
        crosscheck._reset()
        found, _ = crosscheck.check([paper("A", "Rotating trapped fermions in two dimensions", 2017, 40, doi="10.1103/physreva.99.021602",
                                           authors=("B. Lacroix-A-Chez-Toine", "S. N. Majumdar", "G. Schehr"))])
        self.assertEqual(found["A"]["notes"], [{"kind": "year", "s2": 2017, "openalex": 2019}])

    def test_checks_kept_for_the_session(self):
        """doi.org et la recherche par titre ne sont pas redemandés à la copie suivante ; DOI avec « # » encodé."""
        p = paper("A", "Principles of Algebraic Geometry", 1978, 8000, doi="10.9/no#pe", authors=("P. Griffiths", "J. Harris"))
        first = crosscheck.check([p])
        calls = len(self.calls)
        self.assertEqual(crosscheck.check([p]), first)
        self.assertEqual(len(self.calls), calls)  # fiche (inconnue), doi.org et recherche : rien de redemandé
        self.assertTrue(any(url.endswith("10.9/no%23pe") for url, _ in self.calls))

    def test_one_wrong_doi_for_two_papers(self):
        """Même DOI faux pour « part I » et « part II » : chacune sa recherche par titre, chacune son DOI."""
        self.records["10.1/x"] = work("10.1/x", "Something else", 2015, 1, authors=("Someone Else",))
        self.searched["Homogenization of the Foo equation part I"] = [work("10.1/p1", "Homogenization of the Foo equation part I", 2015, 5)]
        self.searched["Homogenization of the Foo equation part II"] = [work("10.1/p2", "Homogenization of the Foo equation part II", 2015, 5)]
        found, _ = crosscheck.check([paper("A", "Homogenization of the Foo equation part I", 2015, 5, doi="10.1/x"),
                                     paper("B", "Homogenization of the Foo equation part II", 2015, 5, doi="10.1/x")])
        self.assertEqual((found["A"]["doi"], found["B"]["doi"]), ("10.1/p1", "10.1/p2"))

    def test_origin_citations_not_compared(self):
        """Citations à None (celles de l'article d'origine, plafonnées) : pas d'écart de citations."""
        self.records["10.1/a"] = work("10.1/a", "Random Matrices", 1991, 5000)
        self.assertEqual(crosscheck.check([paper("A", "Random Matrices", 1991, None, doi="10.1/a")]), ({}, False))

    def test_invalid_doi(self):
        found, _ = crosscheck.check([paper("A", "Principles of Algebraic Geometry", 1978, 8000, doi="10.9/nope",
                                           authors=("P. Griffiths", "J. Harris"))])
        self.assertEqual(found["A"]["notes"], [{"kind": "invalid"}])
        self.handles["10.9/ok"] = True  # inconnu d'OpenAlex mais enregistré : rien à dire
        found, _ = crosscheck.check([paper("B", "A book", 1978, 8000, doi="10.9/ok")])
        self.assertEqual(found, {})

    def test_arxiv_doi_and_abstract(self):
        self.records["10.48550/arxiv.1405.0401"] = work("10.48550/arxiv.1405.0401", "Convexity of the K-energy", 2014, 179,
                                                        authors=("R. Berman", "B. Berndtsson"), abstract="We establish convexity")
        p = paper("A", "Convexity of the K-energy", 2014, 179, arxiv="1405.0401", authors=("Robert J. Berman", "Bo Berndtsson"))
        self.assertEqual(crosscheck.check([p]), ({}, False))
        self.assertEqual(crosscheck.abstract_of(crosscheck._works["10.48550/arxiv.1405.0401"]), "We establish convexity")
        crosscheck.check([p])
        self.assertEqual(len(self.calls), 1)  # fiches gardées : aucune nouvelle requête

    def test_links_of_a_recent_paper(self):
        """Liens d'après OpenAlex : la première œuvre connue avec des références ; DOI dans l'ordre, sans ceux qui n'en
        ont pas ; citations (sur demande) page par page."""
        works = {"10.48550/arxiv.2612.02937": {"id": "https://openalex.org/W1",
                                               "referenced_works": ["https://openalex.org/W10", "https://openalex.org/W11", "https://openalex.org/W12"]}}
        dois = {"W10": "https://doi.org/10.1007/BF02392024", "W12": "https://doi.org/10.48550/arXiv.1003.2523"}

        def get(url, params=None, **_):
            self.calls.append((url, params))
            kind, _, value = params["filter"].partition(":")
            if kind == "doi":
                return Response({"results": [works[value]] if value in works else []})
            if kind == "cites":
                self.assertEqual(value, "W1")
                if params["cursor"] == "*":
                    return Response({"meta": {"next_cursor": "c2"}, "results": [{"id": "W20", "doi": "https://doi.org/10.1/A"}, {"id": "W21", "doi": None}]})
                return Response({"meta": {"next_cursor": "c3"}, "results": [{"id": "W22", "doi": "https://doi.org/10.1/b"}]}) \
                    if params["cursor"] == "c2" else Response({"meta": {"next_cursor": None}, "results": []})
            return Response({"results": [{"id": f"https://openalex.org/{w}", "doi": dois.get(w)} for w in value.split("|")]})
        with mock.patch("httpx.Client.get", side_effect=get):
            self.assertEqual(crosscheck.links(["10.1/unknown", "10.48550/arxiv.2612.02937"]),
                             {"refs": ["10.1007/bf02392024", "10.48550/arxiv.1003.2523"], "cites": []})
            self.assertFalse(any(p["filter"].startswith("cites:") for _, p in self.calls))  # sans `citing` : pas demandées
            self.assertEqual(crosscheck.links(["10.48550/arxiv.2612.02937"], citing=True)["cites"], ["10.1/a", "10.1/b"])
            self.assertEqual(crosscheck.links(["10.1/unknown"], citing=True), {"refs": [], "cites": []})

    def test_openalex_down(self):
        with mock.patch("httpx.Client.get", side_effect=crosscheck.httpx.ConnectError("down")):
            self.assertEqual(crosscheck.check([paper("A", "Random Matrices", 1991, 4526, doi="10.1/a")]), ({}, True))


if __name__ == "__main__":
    unittest.main()
