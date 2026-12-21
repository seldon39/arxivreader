"""Feed : lecture du flux RSS d'arXiv, nettoyage du TeX hors formules."""

import pathlib
import sys
import tempfile
import unittest
from unittest import mock

from app import db, feed, journals, main
from app.feed import parse_rss, tex_text

RSS = """<?xml version='1.0' encoding='UTF-8'?>
<rss xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0">
<channel><title>t</title>
<item>
  <title>$L^2$ bounds on K\\"ahler--Ricci flows</title>
  <link>https://arxiv.org/abs/2610.10575</link>
  <description>arXiv:2610.10575v2 Announce Type: replace
Abstract: We prove $p&gt; n/2$ estimates.</description>
  <category>math.DG</category><category>math.AP</category>
  <pubDate>Fri, 09 Oct 2026 00:00:00 -0400</pubDate>
  <arxiv:announce_type>replace</arxiv:announce_type>
  <dc:creator>Ann Author, Bob Writer</dc:creator>
</item>
<item><title>No id</title><description>Something else</description></item>
</channel></rss>"""


class Feed(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "chemin des fuseaux de macOS")
    def test_time_zone_falls_back_to_macos(self):
        # Python de l'application sur un autre Mac : chemin des fuseaux de l'ordinateur de construction, introuvable
        import zoneinfo
        saved = zoneinfo.TZPATH
        try:
            zoneinfo.reset_tzpath(["/introuvable"])
            zoneinfo.ZoneInfo.clear_cache()
            self.assertEqual(str(feed._zone("America/New_York")), "America/New_York")
        finally:
            zoneinfo.reset_tzpath(saved)

    def test_latest_announcement_day(self):
        from datetime import datetime, timezone
        at = lambda text: feed.latest_announcement_day(datetime.fromisoformat(text).astimezone(timezone.utc))  # noqa: E731
        self.assertEqual(at("2026-10-17T10:00:00-04:00"), "2026-10-16")  # samedi : annonce du vendredi
        self.assertEqual(at("2026-10-18T19:59:00-04:00"), "2026-10-16")  # dimanche avant 20 h
        self.assertEqual(at("2026-10-18T20:00:00-04:00"), "2026-10-19")  # dimanche 20 h : celle du lundi
        self.assertEqual(at("2026-10-14T09:00:00-04:00"), "2026-10-14")  # mercredi matin
        self.assertEqual(at("2026-10-14T21:00:00-04:00"), "2026-10-15")  # mercredi soir

    def test_parse_rss(self):
        (item,) = parse_rss(RSS)
        self.assertEqual((item["arxiv_id"], item["version"], item["announce_type"]), ("2610.10575", 2, "replace"))
        self.assertEqual(item["title"], "$L^2$ bounds on Kähler–Ricci flows")
        self.assertEqual(item["abstract"], "We prove $p> n/2$ estimates.")
        self.assertEqual(item["authors"], ["Ann Author", "Bob Writer"])
        self.assertEqual((item["categories"], item["primary_category"]), (["math.DG", "math.AP"], "math.DG"))
        self.assertEqual(item["announced"], "2026-10-09")

    def test_tex_text_keeps_environments(self):
        text = r"then \begin{equation*} \frac{n}{4} \mathrm{Vol} \end{equation*} and \[ a^{2} \], \(b_{1}\), Bohr--Sommerfeld"
        self.assertEqual(tex_text(text), r"then \begin{equation*} \frac{n}{4} \mathrm{Vol} \end{equation*} and \[ a^{2} \], \(b_{1}\), Bohr–Sommerfeld")

    def test_tex_text_keeps_math(self):
        self.assertEqual(tex_text(r"Poincar\'e--Lelong, $\"a--b$ and {\em see}"), r'Poincaré–Lelong, $\"a--b$ and see')


class BackgroundFailures(unittest.TestCase):
    """Une étape de fond en panne ne bloque pas les autres, mais laisse une ligne dans server.log (niveau WARNING)."""

    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()

    def tearDown(self):
        db.DB_PATH, db.LIBRARY = self.saved

    def test_complete_refresh_logs_each_failed_step(self):
        with mock.patch.object(feed.profile, "followed_author_papers", side_effect=RuntimeError("boom-auteurs")), \
             mock.patch.object(feed.journals, "fetch", side_effect=RuntimeError("boom-revues")), \
             mock.patch.object(feed, "repair_abstracts", side_effect=RuntimeError("boom-resumes")), \
             self.assertLogs("arxivreader.feed", "WARNING") as logs:
            feed._complete_refresh([], [], None)
        text = "\n".join(logs.output)
        for word in ("boom-auteurs", "boom-revues", "boom-resumes"):
            self.assertIn(word, text)
        self.assertIn("feed.followedRefreshed", db.get_settings())  # les étapes restent indépendantes

    def test_quietly_logs(self):
        def broken():
            raise RuntimeError("boom-feed")
        with self.assertLogs("arxivreader.feed", "WARNING") as logs:
            feed._quietly(broken)
        self.assertIn("boom-feed", logs.output[0])
        with self.assertLogs("app.main", "WARNING") as logs:
            main._quietly(broken)
        self.assertIn("boom-feed", logs.output[0])

    def test_journals_in_background_logs(self):
        class Now:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()
        with mock.patch.object(journals, "BACKGROUND", True), \
             mock.patch.object(journals, "fetch", side_effect=RuntimeError("boom-s2")), \
             mock.patch.object(journals.threading, "Thread", Now), \
             self.assertLogs("arxivreader.journals", "WARNING") as logs:
            journals.fetch_later(["ArXiv:2601.00001"])
        self.assertIn("boom-s2", logs.output[0])


if __name__ == "__main__":
    unittest.main()


class OaiDay(unittest.TestCase):
    def test_classification(self):
        from app.feed import parse_oai_day
        xml = """<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListRecords>
        <record><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/"><id>2610.00001</id>
          <version version="v1"><date>Wed, 07 Oct 2026 10:00:00 GMT</date></version>
          <title>New in DG</title><authors>A. One, B. Two and C. Three</authors><categories>math.DG math.AP</categories>
          <abstract>x</abstract></arXivRaw></metadata></record>
        <record><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/"><id>2610.00002</id>
          <version version="v1"><date>Wed, 07 Oct 2026 10:00:00 GMT</date></version>
          <title>Cross</title><authors>D. Four</authors><categories>math.AP math.SP</categories><abstract>x</abstract></arXivRaw></metadata></record>
        <record><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/"><id>2401.00003</id>
          <version version="v1"><date>Mon, 01 Jan 2024 10:00:00 GMT</date></version>
          <version version="v2"><date>Wed, 07 Oct 2026 10:00:00 GMT</date></version>
          <title>Replaced</title><authors>E. Five</authors><categories>math.CV</categories><abstract>x</abstract></arXivRaw></metadata></record>
        <record><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/"><id>2401.00004</id>
          <version version="v1"><date>Mon, 01 Jan 2024 10:00:00 GMT</date></version>
          <version version="v2"><date>Mon, 01 Apr 2024 10:00:00 GMT</date></version>
          <title>Metadata only</title><authors>F. Six</authors><categories>math.DG</categories><abstract>x</abstract></arXivRaw></metadata></record>
        <record><metadata><arXivRaw xmlns="http://arxiv.org/OAI/arXivRaw/"><id>2610.00005</id>
          <version version="v1"><date>Wed, 07 Oct 2026 10:00:00 GMT</date></version>
          <title>Elsewhere</title><authors>G. Seven</authors><categories>math.NT</categories><abstract>x</abstract></arXivRaw></metadata></record>
        </ListRecords></OAI-PMH>"""
        items, token = parse_oai_day(xml, "2026-10-08", ["math.DG", "math.CV", "math.SP"])
        self.assertEqual({i["arxiv_id"]: i["announce_type"] for i in items},
                         {"2610.00001": "new", "2610.00002": "cross", "2401.00003": "replace"})
        self.assertEqual(items[0]["authors"], ["A. One", "B. Two", "C. Three"])
        self.assertIsNone(token)


class SubmissionWindow(unittest.TestCase):
    """Jour d'annonce → fenêtre de dépôt (14 h à New York, jours ouvrés)."""

    def test_weekdays(self):
        from app.feed import submission_window
        start, end = submission_window("2026-10-07")  # mercredi : du lundi au mardi (heure d'été, UTC-4)
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-10-05T18:00:00+00:00", "2026-10-06T17:59:00+00:00"))
        start, end = submission_window("2026-10-06")  # mardi : du vendredi au lundi
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-10-02T18:00:00+00:00", "2026-10-05T17:59:00+00:00"))
        start, end = submission_window("2026-12-07")  # lundi, heure d'hiver (UTC-5) : du jeudi au vendredi
        self.assertEqual((start.isoformat(), end.isoformat()), ("2026-12-03T19:00:00+00:00", "2026-12-04T18:59:00+00:00"))


class PastDayFallback(unittest.TestCase):
    """Jour ancien : l'API de recherche remplace l'OAI-PMH, sans les nouvelles versions."""

    def test_old_day_uses_search_api(self):
        from unittest import mock
        from app import feed, search
        page = [{"key": "2610.00001", "arxiv_id": "2610.00001", "version": 1, "title": "A", "authors": ["X"], "abstract": "",
                 "categories": ["math.DG"], "primary_category": "math.DG", "announced": "2026-09-30", "link": ""},
                {"key": "2610.00002", "arxiv_id": "2610.00002", "version": 2, "title": "B", "authors": ["Y"], "abstract": "",
                 "categories": ["math.AP", "math.SP"], "primary_category": "math.AP", "announced": "2026-09-30", "link": ""}]
        stored = []
        with mock.patch.object(feed, "_fetch_day_oai", side_effect=AssertionError("OAI")), \
             mock.patch.object(search, "_fetch", return_value=(page, 2)) as fetch, \
             mock.patch.object(feed, "_store", side_effect=lambda c, item, **_: stored.append(item)), \
             mock.patch.object(feed.relevance, "fetch_embeddings"), mock.patch.object(feed.journals, "fetch"), \
             mock.patch.object(feed.db, "connect"), mock.patch.object(feed.db, "get_settings", return_value={}), \
             mock.patch.object(feed.db, "save_settings") as save:
            self.assertEqual(feed.fetch_day("2020-10-01", ["math.DG", "math.SP"]), 2)
        self.assertIn("submittedDate:[202009291800 TO 202009301759]", fetch.call_args[0][0])
        self.assertEqual([(i["announce_type"], i["announced"]) for i in stored], [("new", "2020-10-01"), ("cross", "2020-10-01")])
        self.assertEqual(save.call_args[0][0]["feed.partialDays"], ["2020-10-01"])

    def test_slow_oai_falls_back(self):
        from datetime import date, timedelta
        from unittest import mock
        import httpx
        from app import feed, search
        day = next(d for d in (date.today() - timedelta(days=k) for k in range(7)) if d.weekday() < 5).isoformat()
        with mock.patch.object(feed, "_oai_failed", None), \
             mock.patch.object(feed, "_fetch_day_oai", side_effect=httpx.ReadTimeout("slow")) as oai, \
             mock.patch.object(search, "_fetch", return_value=([], 0)) as fetch, \
             mock.patch.object(feed.relevance, "fetch_embeddings"), mock.patch.object(feed.journals, "fetch"), mock.patch.object(feed.db, "connect"), \
             mock.patch.object(feed.db, "get_settings", return_value={}), mock.patch.object(feed.db, "save_settings"):
            feed.fetch_day(day, ["math.DG"])
            self.assertTrue(oai.called and fetch.called)
            self.assertIsNotNone(feed._oai_failed)
            oai.reset_mock()
            feed.fetch_day(day, ["math.DG"])  # échec récent : l'OAI-PMH n'est pas réessayé
            self.assertFalse(oai.called)


class PastDayGuards(unittest.TestCase):
    """Jours anciens : week-end, page vide passagère, jour d'annonce déjà connu."""

    def setUp(self):
        import pathlib, tempfile
        from app import db
        self.saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()

    def tearDown(self):
        from app import db
        db.DB_PATH, db.LIBRARY = self.saved

    def test_weekend_is_not_fetched(self):
        from unittest import mock
        from app import feed, search
        with mock.patch.object(search, "_fetch") as fetch, mock.patch.object(feed, "_fetch_day_oai") as oai:
            self.assertEqual(feed.fetch_day("2020-10-03", ["math.DG"]), 0)  # samedi
        self.assertFalse(fetch.called or oai.called)

    def test_empty_page_is_an_error_not_an_empty_day(self):
        from unittest import mock
        from app import db, feed, search
        with mock.patch.object(search, "_fetch", return_value=([], 40)):
            with self.assertRaises(feed.FeedError):
                feed.fetch_day("2020-10-01", ["math.DG"])
        self.assertNotIn("2020-10-01", db.get_settings().get("feed.days") or {})

    def test_known_announcement_kept(self):
        from unittest import mock
        from app import db, feed, search
        item = {"key": "2009.00001", "arxiv_id": "2009.00001", "version": 2, "title": "A", "authors": ["X"], "abstract": "",
                "categories": ["math.DG"], "primary_category": "math.DG", "announced": "2020-10-05", "announce_type": "replace",
                "link": ""}
        with db.connect() as connection:
            feed._store(connection, item)  # vu par le RSS : nouvelle version annoncée le 5 octobre
        with mock.patch.object(search, "_fetch", return_value=([dict(item, announced="2020-09-30")], 1)), \
             mock.patch.object(feed.relevance, "fetch_embeddings"), mock.patch.object(feed.journals, "fetch"):
            feed.fetch_day("2020-10-01", ["math.DG"])
        with db.connect() as connection:
            row = connection.execute("SELECT announced, announce_type FROM feed_items WHERE key = '2009.00001'").fetchone()
        self.assertEqual((row["announced"], row["announce_type"]), ("2020-10-05", "replace"))

    def test_math_ph_follows_math_mp(self):
        from unittest import mock
        from app import feed, search
        page = [{"key": "2009.00002", "arxiv_id": "2009.00002", "version": 1, "title": "B", "authors": [], "abstract": "",
                 "categories": ["math-ph", "math.MP"], "primary_category": "math-ph", "announced": "", "link": ""}]
        with mock.patch.object(search, "_fetch", return_value=(page, 1)):
            items = feed._fetch_day_api("2020-10-01", ["math.MP"])
        self.assertEqual(items[0]["announce_type"], "new")


class RecommendationsKeepStoredText(unittest.TestCase):
    """Recommandation sans résumé, titre ou auteurs chez Semantic Scholar : ceux déjà en base restent."""

    def setUp(self):
        saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        self.addCleanup(lambda: (setattr(db, "DB_PATH", saved[0]), setattr(db, "LIBRARY", saved[1])))

    def test_missing_fields_do_not_erase(self):
        with db.connect() as connection:
            connection.execute("INSERT INTO feed_items (key, arxiv_id, title, authors, abstract, categories, announced, in_arxiv) "
                               "VALUES ('2601.00001', '2601.00001', 'Kept title', '[\"A. Author\"]', 'Kept abstract', '[]', '2026', 0)")
        paper = {"paperId": "p", "externalIds": {"ArXiv": "2601.00001"}, "title": None, "authors": [], "abstract": None}
        reply = mock.Mock(status_code=200, json=lambda: {"recommendedPapers": [paper]}, raise_for_status=lambda: None)
        client = mock.MagicMock()
        client.__enter__.return_value.post.return_value = reply
        with mock.patch.object(feed, "_client", return_value=client), mock.patch.object(feed, "_positive_negative", return_value=(["x"], [])), \
             mock.patch.object(feed.relevance, "fetch_embeddings"), mock.patch.object(feed.journals, "store"):
            self.assertEqual(feed.refresh_recommendations(), 1)
        item = feed.get_item("2601.00001")
        self.assertEqual((item["title"], item["authors"], item["abstract"], item["s2_rank"]),
                         ("Kept title", ["A. Author"], "Kept abstract", 0))


class RefreshDoesNotWait(unittest.TestCase):
    """Mise à jour : les annonces du jour tout de suite ; auteurs suivis et revues ensuite, en arrière-plan."""

    def test_followed_authors_in_background(self):
        import pathlib
        import tempfile
        import threading
        import time
        from unittest import mock
        from app import db, feed
        saved = (db.DB_PATH, db.LIBRARY)
        tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY = tmp / "test.db", tmp
        db.init()
        started, release = threading.Event(), threading.Event()

        def slow_followed(categories):
            started.set()
            release.wait(5)  # API de recherche d'arXiv très lente
            return []
        client = mock.MagicMock()
        client.__enter__.return_value.get.return_value = mock.Mock(text=RSS, raise_for_status=lambda: None)
        try:
            with mock.patch.object(feed, "_client", return_value=client), mock.patch.object(feed.profile, "followed_author_papers", side_effect=slow_followed), \
                 mock.patch.object(feed.relevance, "fetch_embeddings"), mock.patch.object(feed.journals, "fetch"), mock.patch.object(feed, "repair_abstracts"):
                begin = time.time()
                self.assertEqual(feed.refresh_arxiv(["math.DG"]), 1)
                self.assertLess(time.time() - begin, 1)  # pas d'attente des auteurs suivis
                self.assertTrue(started.wait(2))         # mais ils sont bien cherchés
                release.set()
                time.sleep(0.2)
                # flux vide (week-end) sur une bibliothèque neuve : la dernière annonce est lue à la place
                client.__enter__.return_value.get.return_value = mock.Mock(text=RSS.replace(RSS[RSS.index("<item>"):RSS.index("</channel>")], ""),
                                                                           raise_for_status=lambda: None)
                with mock.patch.object(feed, "fetch_day", return_value=42) as fetch_day, \
                     mock.patch.object(feed, "known_days", return_value={}):
                    self.assertEqual(feed.refresh_arxiv(["math.DG"]), 42)
                fetch_day.assert_called_once_with(feed.latest_announcement_day(), ["math.DG"], None)
                # jour férié : aucune annonce ce jour-là, celle du jour ouvré précédent est lue
                with mock.patch.object(feed, "fetch_day", side_effect=[0, 37]) as fetch_day, \
                     mock.patch.object(feed, "known_days", return_value={}), \
                     mock.patch.object(feed, "latest_announcement_day", return_value="2026-11-26"):  # jeudi
                    self.assertEqual(feed.refresh_arxiv(["math.DG"]), 37)
                self.assertEqual([c.args[0] for c in fetch_day.call_args_list], ["2026-11-26", "2026-11-25"])
                # lundi férié déjà vérifié (0 en base) : vendredi directement ; vendredi déjà en base : rien à lire
                with mock.patch.object(feed, "fetch_day", return_value=12) as fetch_day, \
                     mock.patch.object(feed, "known_days", return_value={"2026-09-07": 0}), \
                     mock.patch.object(feed, "latest_announcement_day", return_value="2026-09-07"):
                    self.assertEqual(feed.refresh_arxiv(["math.DG"]), 12)
                fetch_day.assert_called_once_with("2026-09-04", ["math.DG"], None)
                with mock.patch.object(feed, "fetch_day") as fetch_day, \
                     mock.patch.object(feed, "known_days", return_value={"2026-10-16": 73}), \
                     mock.patch.object(feed, "latest_announcement_day", return_value="2026-10-16"):
                    self.assertEqual(feed.refresh_arxiv(["math.DG"]), 0)
                fetch_day.assert_not_called()
        finally:
            db.DB_PATH, db.LIBRARY = saved
