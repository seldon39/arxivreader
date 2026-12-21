"""Alertes de citation : articles qui citent les vôtres (Semantic Scholar simulé, base temporaire)."""

import pathlib
import tempfile
import unittest

from app import alerts, citations, db, feed, profile


def paper(paper_id, title, arxiv=None):
    return {"paperId": paper_id, "title": title, "authors": [{"name": "A. Author"}], "abstract": "…",
            "externalIds": {"ArXiv": arxiv} if arxiv else {}, "publicationDate": "2026-10-01", "url": f"https://s2/{paper_id}"}


class Citations(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY, citations.fetch, alerts.display, citations.time.sleep)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        profile.add_item("mine", "My first paper", ref="2601.00001")
        profile.add_item("mine", "My second paper", ref="2601.00002")
        self.citing = {"ArXiv:2601.00001": [paper("a", "Citing both", "2610.00001")],
                       "ArXiv:2601.00002": [paper("a", "Citing both", "2610.00001"), paper("b", "Off arXiv")]}
        citations.fetch = lambda key, api_key=None: self.citing[key]
        citations.time.sleep = lambda seconds: None
        self.notified = []
        alerts.display = lambda *message: self.notified.append(message)

    def tearDown(self):
        db.DB_PATH, db.LIBRARY, citations.fetch, alerts.display, citations.time.sleep = self.saved

    def test_first_check_then_new_citation(self):
        self.assertEqual(citations.check(force=True), [])  # premier passage : rien d'annoncé
        self.assertEqual(self.notified, [])
        items = {i["key"]: i for i in feed.list_items("arxiv")}
        self.assertEqual(items["2610.00001"]["citing"], ["My first paper", "My second paper"])
        self.assertIn("s2:b", items)  # sans version arXiv : gardé, signalé « Hors arXiv »
        self.assertEqual(alerts.unseen(), [])  # l'existant ne compte pas comme nouveau
        self.citing["ArXiv:2601.00001"].append(paper("c", "A brand new citation", "2610.00009"))
        self.assertEqual(citations.check(), [])  # moins d'un jour après : pas de nouvelle requête
        new = citations.check(force=True)
        self.assertEqual([n["key"] for n in new], ["2610.00009"])
        self.assertEqual(len(self.notified), 1)
        self.assertEqual(self.notified[0][3], "#/arxiv/2610.00009")  # un clic : l'article citant
        self.assertIn("2610.00009", alerts.unseen())  # pastille du feed
        db.save_settings({"notifyCitations": False})
        self.citing["ArXiv:2601.00002"].append(paper("d", "Another one"))
        citations.check(force=True)
        self.assertEqual(len(self.notified), 1)  # notification désactivée

    def forget_my_papers(self):
        for item in profile.list_items():
            profile.remove_item(item["id"])

    def test_profile_filled_after_the_first_pass(self):
        """Première vérification avant tout « Mes articles » : les citations existantes ne sont pas annoncées ensuite."""
        self.forget_my_papers()
        self.assertEqual(citations.check(force=True), [])
        profile.add_item("mine", "My first paper", ref="2601.00001")
        self.assertEqual(citations.check(), [])  # aussitôt (la vérification vide ne compte pas), sans rien annoncer
        self.assertEqual((self.notified, alerts.unseen()), ([], []))
        self.assertIn("2610.00001", {i["key"] for i in feed.list_items("arxiv")})

    def test_paper_added_later_keeps_its_old_citations_quiet(self):
        citations.check(force=True)
        alerts.unseen()
        profile.add_item("mine", "My third paper", ref="2601.00003")
        self.citing["ArXiv:2601.00003"] = [paper("old", "An old citation", "2501.00001")]
        self.citing["ArXiv:2601.00001"].append(paper("new", "New, citing both", "2610.00009"))
        self.citing["ArXiv:2601.00003"].append(paper("new", "New, citing both", "2610.00009"))
        new = citations.check(force=True)
        self.assertEqual([n["key"] for n in new], ["2610.00009"])  # cite aussi un article déjà suivi : annoncé
        self.assertEqual(alerts.unseen(), ["2610.00009"])
        self.citing["ArXiv:2601.00003"].append(paper("later", "Later citation", "2610.00010"))
        self.assertEqual([n["key"] for n in citations.check(force=True)], ["2610.00010"])

    def test_first_pass_interrupted(self):
        """Semantic Scholar en panne au milieu du premier passage : les citations déjà lues ne gonflent pas la pastille."""
        alerts.unseen()
        second = self.citing.pop("ArXiv:2601.00002")
        self.assertEqual(citations.check(force=True), [])
        self.assertIn("2610.00001", {i["key"] for i in feed.list_items("arxiv")})
        self.assertEqual(alerts.unseen(), [])
        self.citing["ArXiv:2601.00002"] = second
        self.assertEqual(citations.check(force=True), [])
        self.assertEqual((self.notified, alerts.unseen()), ([], []))

    def test_library_from_before_the_polled_setting(self):
        """Réglages d'une version précédente : liste connue non vide, les articles actuels comptent comme relevés ;
        liste vide (vérification faite sans « Mes articles »), rien n'est annoncé."""
        db.save_settings({"citations.known": ["2610.00001"]})
        self.assertEqual([n["key"] for n in citations.check(force=True)], ["s2:b"])
        self.notified.clear()
        with db.connect() as connection:
            connection.execute("DELETE FROM settings WHERE key = 'citations.polled'")
        db.save_settings({"citations.known": []})
        self.assertEqual(citations.check(force=True), [])
        self.assertEqual(self.notified, [])


if __name__ == "__main__":
    unittest.main()
