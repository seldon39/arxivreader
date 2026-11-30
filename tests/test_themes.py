"""Thèmes des papiers liés : grappes de liens, fond du graphe, noms en groupes de mots, résultat stable."""

import itertools
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from app import themes


def family(key, title, size=6, strength=6, first=0):
    ids = [f"{key}{i}" for i in range(first, first + size)]
    nodes = [{"id": u, "title": title.format(i), "authors": [f"Ann {key.upper()}uthor"], "year": 2000 + i} for i, u in enumerate(ids)]
    return nodes, [[a, b, strength, 1] for a, b in itertools.combinations(ids, 2)]


def graph():
    """Deux familles d'articles bien liées entre elles, presque pas l'une à l'autre, plus un article isolé."""
    nodes, edges = [], []
    for key, title in {"t": "Toeplitz operators and Berezin quantization {}", "k": "Extremal metrics and K-stability {}"}.items():
        n, e = family(key, title)
        nodes, edges = nodes + n, edges + e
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

    def test_homogeneous_field_is_one_theme(self):
        """Quarante articles du même domaine, liés partout : aucun découpage artificiel (la page colore par année)."""
        nodes, edges = [], []
        for key in "abcd":  # quatre « paquets » un peu plus liés en eux, mais autant liés entre eux
            n, e = family(key, "Bergman kernel expansion on symplectic manifolds {}", size=10, strength=6)
            nodes, edges = nodes + n, edges + e
        for a, b in itertools.combinations([n["id"] for n in nodes], 2):
            if a[0] != b[0]:
                edges.append([a, b, 5, 1])
        self.assertEqual(themes.themes(nodes, edges), ([], {}))

    def test_at_most_six_themes(self):
        """Huit domaines bien séparés (100 articles avec une clé) : six couleurs seulement, les plus petits dans « Autres »."""
        nodes, edges = [], []
        words = ["Toeplitz", "Anderson", "Coulomb", "Hall", "Calabi", "Szego", "Markov", "Hawking"]
        for i, word in enumerate(words):
            n, e = family(chr(97 + i), word + " problem number {}", size=10 - i // 2 if i < 6 else 4)
            nodes, edges = nodes + n, edges + e
        found, rank = themes.themes(nodes, edges)
        self.assertEqual(len([t for t in found if not t["others"]]), themes.MAX_THEMES)
        self.assertTrue(found[-1]["others"])
        self.assertEqual(found[-1]["count"], 8)
        self.assertEqual(rank["g0"], rank["h0"])
        self.assertEqual(rank["g0"], len(found) - 1)

    def test_background_references_go_to_others(self):
        """Articles sans lien (manuels, références d'un autre domaine) : « Autres », pas un faux thème."""
        nodes, edges = graph()
        nodes += [{"id": f"bg{i}", "title": title, "authors": ["B"], "year": 1980 + i}
                  for i, title in enumerate(["Markov chains and mixing times", "Hawking radiation", "Group theory textbook"])]
        found, rank = themes.themes(nodes, edges)
        self.assertEqual([t["others"] for t in found], [False, False, True])
        self.assertEqual(found[-1]["count"], 3)
        self.assertTrue(all(rank[f"bg{i}"] == 2 for i in range(3)))
        self.assertEqual(rank["z"], rank["t0"])  # l'article isolé de même sujet n'y va pas

    def test_names_are_noun_phrases(self):
        found, rank = themes.themes(*graph())
        self.assertEqual(found[rank["t0"]]["name"], "Toeplitz operators, Berezin quantization")
        self.assertEqual(found[rank["k0"]]["name"], "Extremal metrics")

    def test_no_name_ends_on_a_dangling_adjective(self):
        for title in ("Maryland model sharp", "Quantum Hall integer", "Counting statistics random", "Free entropy"):
            for phrase in themes._phrases(title):
                self.assertNotIn(phrase.split()[-1], themes.ADJECTIVES, phrase)
        self.assertIn("maryland model", themes._phrases("The Maryland model"))
        self.assertNotIn("sharp", themes._phrases("Maryland model sharp"))

    def test_fast_on_a_hundred_papers(self):
        nodes, edges = [], []
        for key, title in zip("abcde", ["Zeros of random polynomials {}", "Extremal metrics {}", "Quantum Hall effect {}",
                                        "Anderson localization {}", "Toeplitz operators {}"]):
            n, e = family(key, title, size=20, strength=5)
            nodes, edges = nodes + n, edges + e
        start = time.time()
        found, _ = themes.themes(nodes, edges)
        self.assertLess(time.time() - start, 0.5)
        self.assertEqual(len(found), 5)

    def test_same_result_whatever_the_hash_seed(self):
        """PYTHONHASHSEED change l'ordre des ensembles : les thèmes et leurs noms ne doivent pas en dépendre."""
        code = "import json; from tests.test_themes import graph; from app import themes; print(json.dumps(themes.themes(*graph())))"
        root = Path(__file__).resolve().parent.parent
        outputs = {subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
                                  env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("1", "2", "31337")}
        self.assertEqual(len(outputs), 1)
        self.assertTrue(outputs.pop().strip())


if __name__ == "__main__":
    unittest.main()
