"""Alertes : premier passage silencieux, notification des seuls nouveaux articles, articles vus."""

import json
import pathlib
import tempfile
import unittest
from unittest import mock

from app import alerts, citations, db, profile


def paper(key, author="Xiaonan Ma"):
    return {"key": key, "arxiv_id": key, "version": 1, "title": f"Paper {key}", "authors": [author, "Other Person"],
            "abstract": "", "categories": ["math.DG"], "primary_category": "math.DG",
            "announced": "2099-01-01", "link": f"https://arxiv.org/abs/{key}"}


class Alerts(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        profile.add_item("author", "Xiaonan Ma")

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def run_check(self, papers):
        with mock.patch.object(profile, "followed_author_papers", return_value=papers), \
                mock.patch.object(alerts, "notify") as notify:
            new = alerts.check(["math.DG"])
        return new, notify

    def test_first_check_is_silent_then_only_new_papers(self):
        new, notify = self.run_check([paper("2601.00001")])
        self.assertEqual((new, notify.called), ([], False))
        new, notify = self.run_check([paper("2601.00001"), paper("2601.00002")])
        self.assertEqual([p["key"] for p in new], ["2601.00002"])
        notify.assert_called_once()
        new, notify = self.run_check([paper("2601.00001"), paper("2601.00002")])
        self.assertEqual((new, notify.called), ([], False))

    def test_setting_disables_notifications(self):
        self.run_check([])
        db.save_settings({"notifyFollowed": False})
        new, notify = self.run_check([paper("2601.00003")])
        self.assertEqual((len(new), notify.called), (1, False))

    def test_unseen_and_seen(self):
        self.run_check([paper("2601.00001")])
        self.assertEqual(alerts.unseen(), [])  # première fois : l'existant compte comme vu
        self.run_check([paper("2601.00001"), paper("2601.00004")])
        self.assertEqual(alerts.unseen(), ["2601.00004"])
        alerts.mark_seen()
        self.assertEqual(alerts.unseen(), [])

    def test_old_papers_of_a_newly_followed_author_are_not_notified(self):
        self.run_check([])
        old = paper("2601.00005")
        old["announced"] = "2000-01-01"
        new, notify = self.run_check([old, paper("2601.00006")])
        self.assertEqual(len(new), 2)
        self.assertEqual([p["key"] for p in notify.call_args[0][0]], ["2601.00006"])  # seul le récent est annoncé

    def test_unfollowed_author_leaves_the_followed_section(self):
        self.run_check([paper("2601.00007")])
        for item in profile.list_items():
            profile.remove_item(item["id"])
        self.run_check([])
        self.assertEqual(alerts.recent_followed(), [])

    def test_paper_first_seen_elsewhere_gets_its_categories(self):
        """Auteur suivi « math.DG seulement » : article d'abord enregistré par les citations ou les recommandations (sans
        catégories ni résumé), puis trouvé par la recherche de l'auteur : il reste dans la section."""
        import time
        for item in profile.list_items():
            profile.remove_item(item["id"])
        profile.add_item("author", "Xiaonan Ma", only=["math.DG"])
        with db.connect() as connection:
            citations._store(connection, {"paperId": "p", "title": "Paper", "authors": [{"name": "X. Ma"}], "abstract": None,
                                          "externalIds": {"ArXiv": "2601.00012"}, "year": 2026}, "My paper")
        found = paper("2601.00012")
        found.update(abstract="From arXiv", announced=time.strftime("%Y-%m-%d"))
        self.run_check([found])
        with db.connect() as connection:
            row = connection.execute("SELECT * FROM feed_items WHERE key = '2601.00012'").fetchone()
        self.assertEqual((row["followed"], row["categories"], row["primary_category"], row["abstract"], row["announced"]),
                         (1, '["math.DG"]', "math.DG", "From arXiv", found["announced"]))
        self.assertEqual(json.loads(row["authors"]), found["authors"])

    def test_removing_an_author_empties_the_section_at_once(self):
        from fastapi.testclient import TestClient
        from app import main
        self.run_check([paper("2601.00009")])
        self.assertEqual(len(alerts.recent_followed()), 1)
        client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")
        for item in profile.list_items():
            self.assertEqual(client.delete(f"/api/profile/items/{item['id']}").status_code, 200)
        self.assertEqual(alerts.recent_followed(), [])  # sans nouvelle vérification

    def test_seen_keys_are_restricted_to_followed_papers(self):
        self.run_check([paper("2601.00008")])
        alerts.unseen()
        alerts.mark_seen(["2601.00008", "anything-else"])
        self.assertEqual(db.get_settings()["alerts.seen"], ["2601.00008"])

    @mock.patch.object(alerts.sys, "platform", "darwin")
    def test_notification_text(self):
        with mock.patch.object(alerts, "OUTBOX", db.LIBRARY / "absent"), mock.patch.object(alerts.subprocess, "run") as run:
            alerts.notify([paper("1"), paper("2"), paper("3"), paper("4")])
        script = run.call_args[0][0][2]
        self.assertIn("4 nouveaux articles", script)
        self.assertIn("Xiaonan Ma", script)
        with mock.patch.object(alerts, "OUTBOX", db.LIBRARY / "absent"), mock.patch.object(alerts.subprocess, "run") as run:
            alerts.notify([{**paper("5"), "title": 'Quote " and \\ ' + "x" * 400}])
        script = run.call_args[0][0][2]
        self.assertIn('\\"', script)
        self.assertLess(len(script), 420)  # titre coupé

    @mock.patch.object(alerts.sys, "platform", "darwin")
    def test_notification_through_the_app(self):
        outbox = db.LIBRARY / "notifications"
        outbox.mkdir()
        with mock.patch.object(alerts, "OUTBOX", outbox), mock.patch.object(alerts.subprocess, "run") as run:
            alerts.notify([paper("2601.00011")])
            alerts.notify([paper("1"), paper("2"), paper("3"), paper("4")])
        run.assert_not_called()  # pas d'AppleScript : l'application les affiche à son nom
        files = sorted(outbox.iterdir())
        self.assertEqual([f.suffix for f in files], [".json", ".json"])  # rien de partiel (.tmp)
        first, summary = (json.loads(f.read_text(encoding="utf-8")) for f in files)
        self.assertEqual((first["subtitle"], first["body"], first["route"]),
                         ("Xiaonan Ma — nouvel article", "Paper 2601.00011", "#/arxiv/2601.00011"))
        self.assertEqual(summary["route"], "#/feed")  # résumé : le feed

    @mock.patch.object(alerts.sys, "platform", "win32")
    def test_windows_notification(self):
        with mock.patch.object(alerts.subprocess, "run") as run:
            alerts.notify([{**paper("5"), "title": 'Quote " and $(evil) ' + "x" * 400}])
        argv, env = run.call_args[0][0], run.call_args[1]["env"]
        self.assertEqual(argv[0], "powershell.exe")
        self.assertNotIn("evil", argv[-1])  # textes passés par l'environnement, jamais dans le script
        toast = json.loads(env["ARXIVREADER_TOAST"])
        self.assertTrue(toast["body"].startswith('Quote " and $(evil)'))
        self.assertLessEqual(len(toast["body"]), 240)

    def test_who(self):
        self.assertEqual(alerts._who(paper("x", "X. Ma")), "X. Ma")  # forme abrégée reconnue
        self.assertIsNone(alerts._who(paper("y", "Xin Ma")))  # homonyme de même initiale : pas Xiaonan Ma
        self.assertIn('\\"', alerts._quote('Title with "quotes"'))


if __name__ == "__main__":
    unittest.main()
