"""Thèmes des papiers liés : grappes de liens, noms tirés des titres, résultat stable."""

import itertools
import unittest

from app import themes


def graph():
    """Deux familles d'articles bien liées entre elles, presque pas l'une à l'autre, plus un article isolé."""
    nodes, edges = [], []
    families = {"t": "Toeplitz operators and Berezin quantization {}", "k": "Extremal metrics and K-stability {}"}
    for key, title in families.items():
        ids = [f"{key}{i}" for i in range(6)]
        nodes += [{"id": u, "title": title.format(i), "authors": [f"Ann {key.upper()}uthor"], "year": 2000 + i} for i, u in enumerate(ids)]
        edges += [[a, b, 6, 1] for a, b in itertools.combinations(ids, 2)]
    edges.append(["t0", "k0", 3, 0])
    nodes.append({"id": "z", "title": "Toeplitz operators on the circle", "authors": ["Z"], "year": 1990})
    return nodes, edges


class Themes(unittest.TestCase):
    def test_two_families_two_named_themes(self):
        found, rank = themes.themes(*graph())
        self.assertEqual([t["count"] for t in found], [7, 6])  # l'isolé rejoint la famille dont le titre lui ressemble
        self.assertEqual(rank["z"], rank["t0"])
        self.assertNotEqual(rank["t0"], rank["k0"])
        self.assertIn("Toeplitz", found[rank["t0"]]["name"])
        self.assertIn("Extremal", found[rank["k0"]]["name"])
        self.assertFalse(any(t["others"] for t in found))

    def test_same_result_every_time(self):
        self.assertEqual(themes.themes(*graph()), themes.themes(*graph()))

    def test_small_graph_has_no_themes(self):
        nodes, edges = graph()
        self.assertEqual(themes.themes(nodes[:4], edges), ([], {}))


if __name__ == "__main__":
    unittest.main()
