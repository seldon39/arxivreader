"""Fichiers TeX de l'ordinateur : lecture de la source, identifiants stables, bibliographie, compilation (quand TeX
est installé), livres (numérotation par chapitre), place d'un passage retrouvé après recompilation."""

import os
import pathlib
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app import annotations, db, library, main, texfile, texstructure

ARTICLE = r"""\documentclass{amsart}
\usepackage{amsthm}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\newtheorem{proposition}[theorem]{Proposition}
\title{Averages on the sphere\thanks{Draft}}
\author{First Author}
\author{Second Author}
\begin{document}
\begin{abstract}We study averages.\end{abstract}
\maketitle
\input{sections/intro}
\section{Results}
\begin{lemma}\label{lem:a}Lemma A.\end{lemma}
\begin{proof}See \cite{knuth}.\end{proof}
\begin{lemma}\label{lem:unused}Unused.\end{lemma}
\begin{proof}Trivial.\end{proof}
\begin{theorem}\label{thm:main}By Lemma~\ref{lem:a} and \ref{lem:trace}.\end{theorem}
\begin{proposition}\label{prop:b}No proof.\end{proposition}
\bibliographystyle{plain}
\bibliography{refs}
\end{document}
"""
BIB = "@book{knuth, author={Donald Knuth}, title={The TeXbook}, year={1984}, publisher={AW}}\n"
BOOK = r"""\documentclass{book}
\usepackage{amsthm}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\begin{document}
\chapter{First}
\section{Start}
\begin{lemma}\label{l1}A.\end{lemma}\begin{proof}x\end{proof}
\chapter{Second}
\section{Next}
\begin{theorem}B by Lemma \ref{l1}.\end{theorem}\begin{proof}By \ref{l1}.\end{proof}
\appendix
\chapter{Extra}
\section{More}
\begin{lemma}C.\end{lemma}
\end{document}
"""
REAL_BUILD_DIR = texfile.build_dir  # les tests de TexFile le remplacent : celui-ci reste le vrai
HAS_TEX = bool(texfile.find_tool("latexmk") or texfile.find_tool("pdflatex"))


# programme qui en lance un autre (comme latexmk) puis ne finit pas ; le petit-fils garde la sortie ouverte : tant qu'il
# vit, _run ne rend pas la main
ENDLESS = ("import pathlib,subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); "
           "pathlib.Path(sys.argv[1]).write_text('x'); time.sleep(20)")


class Shutdown(unittest.TestCase):
    """Arrêt du serveur : TeX et LaTeXML en cours arrêtés avec ce qu'ils ont lancé, rien d'autre lancé ensuite."""

    def test_server_shutdown_stops_running_programs(self):
        # serveur dans un processus à part, sur une bibliothèque vide : son démarrage ne touche à rien d'autre
        script = """
import os, sys, threading, time
from fastapi.testclient import TestClient
from app import main, texfile
ready, ENDLESS = sys.argv[1], sys.argv[2]
outcome = []
def job():
    try:
        texfile._run([sys.executable, "-c", ENDLESS, ready], os.path.dirname(ready), dict(os.environ), 60)
    except texfile.Stopped:
        outcome.append("stopped")
with TestClient(main.app):
    thread = threading.Thread(target=job, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not os.path.exists(ready) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert os.path.exists(ready)
thread.join(8)
try:  # étape suivante d'une tâche : pas lancée
    texfile._run([sys.executable, "-c", "pass"], os.path.dirname(ready), dict(os.environ), 10)
except texfile.Stopped:
    outcome.append("refused")
print(thread.is_alive(), outcome)
"""
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "ARXIVREADER_LIBRARY": folder, "ARXIVREADER_NO_ALERTS": "1", "ARXIVREADER_NO_SNAPSHOT": "1",
                   "ARXIVREADER_KEYCHAIN": "", "ARXIVREADER_TOKEN": "", "ARXIVREADER_WATCH_PARENT": ""}
            done = subprocess.run([sys.executable, "-c", script, str(pathlib.Path(folder, "ready")), ENDLESS], env=env,
                                  cwd=pathlib.Path(__file__).resolve().parent.parent, capture_output=True, text=True, timeout=90)
        self.assertEqual(done.stdout.strip(), "False ['stopped', 'refused']", done.stderr[-2000:])

    @unittest.skipUnless(hasattr(signal, "SIGHUP"), "SIGHUP : Mac et Linux")
    def test_closing_the_terminal_is_a_clean_shutdown(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "ARXIVREADER_LIBRARY": folder, "ARXIVREADER_NO_ALERTS": "1", "ARXIVREADER_NO_SNAPSHOT": "1",
                   "ARXIVREADER_KEYCHAIN": "", "ARXIVREADER_TOKEN": "essai", "ARXIVREADER_WATCH_PARENT": "",
                   "ARXIVREADER_PORT": str(port)}
            server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level",
                                       "warning"], env=env, cwd=pathlib.Path(__file__).resolve().parent.parent,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                token = pathlib.Path(folder, "server.token")  # écrit au démarrage, retiré par l'arrêt normal
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    try:
                        socket.create_connection(("127.0.0.1", port), timeout=1).close()
                        break
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(token.exists())
                server.send_signal(signal.SIGHUP)
                server.wait(timeout=20)
                self.assertFalse(token.exists())
            finally:
                if server.poll() is None:
                    server.kill()
                    server.wait()


@unittest.skipUnless(hasattr(os, "getuid"), "dossier temporaire partagé : POSIX seulement")
class BuildDir(unittest.TestCase):
    """Dossier de compilation dans un /tmp partagé : propre à l'utilisateur, en 0700, jamais un lien ni le dossier d'un autre."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.object(texfile.tempfile, "gettempdir", lambda: str(self.tmp))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.tmp / f"arxivreader-tex-{os.getuid()}"

    def test_private_root(self):
        folder = REAL_BUILD_DIR("tex-abc")
        self.assertEqual(folder, self.root / "tex-abc")
        self.assertTrue(folder.is_dir())
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        self.assertEqual(REAL_BUILD_DIR("tex-abc"), folder)  # d'une fois à l'autre : le même

    def test_symlink_is_refused(self):
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self.root.symlink_to(elsewhere)
        with self.assertRaises(texfile.TexError):
            REAL_BUILD_DIR("tex-abc")
        self.assertEqual(list(elsewhere.iterdir()), [])  # rien écrit à travers le lien

    def test_folder_of_someone_else_is_refused(self):
        self.root.mkdir()
        real = self.root.lstat()
        foreign = types.SimpleNamespace(st_mode=real.st_mode, st_uid=real.st_uid + 1)  # la racine est celle d'un autre
        with mock.patch.object(texfile.Path, "lstat", lambda path: foreign):
            with self.assertRaises(texfile.TexError):
                REAL_BUILD_DIR("tex-abc")


class TexFile(unittest.TestCase):
    def setUp(self):
        self.saved = (db.DB_PATH, db.LIBRARY, library.PAPERS)
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        db.DB_PATH, db.LIBRARY, library.PAPERS = self.tmp / "test.db", self.tmp, self.tmp / "papers"
        db.init()
        self.build = mock.patch.object(texfile, "build_dir", lambda pid: (self.tmp / "build" / pid).mkdir(parents=True, exist_ok=True)
                                       or self.tmp / "build" / pid)
        self.build.start()
        self.project = self.tmp / "my draft"  # espace dans le chemin, comme souvent
        (self.project / "sections").mkdir(parents=True)
        (self.project / "main.tex").write_text(ARTICLE, encoding="utf-8")
        (self.project / "sections" / "intro.tex").write_text("\\section{Introduction}\nSee \\cite{knuth}.\n", encoding="utf-8")
        (self.tmp / "bib").mkdir()
        (self.tmp / "bib" / "refs.bib").write_text(BIB, encoding="utf-8")
        self.client = TestClient(main.app, base_url=f"http://{main.HOST}:{main.PORT}")

    def tearDown(self):
        self.build.stop()
        db.DB_PATH, db.LIBRARY, library.PAPERS = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_source_meta_and_bibliographies(self):
        files = texfile.read_project(self.project / "main.tex")
        self.assertEqual(sorted(files), ["main.tex", "sections/intro.tex"])
        text = texstructure._expand(files, "main.tex")
        self.assertEqual(texfile._meta(text, "main"), ("Averages on the sphere", ["First Author", "Second Author"], "We study averages."))
        self.assertEqual(texfile._bibliographies(text), ["refs.bib"])
        self.assertEqual(texfile._bibliographies(r"\addbibresource{a.bib}\bibliography{b,c}"), ["a.bib", "b.bib", "c.bib"])

    def test_theorems_declared_in_a_package_of_the_project(self):
        (self.project / "preamble.sty").write_text("\\ProvidesPackage{preamble}\n\\RequirePackage{amsthm}\n"
                                                   "\\newtheorem{thm}{Theorem}[section] % main results\n"
                                                   "\\newtheorem{lem}[thm]\n  {Lemma}\n\\def\\pre@x{1}\n", encoding="utf-8")  # suite à la ligne
        (self.project.parent / "outside.sty").write_text("\\newtheorem{out}{Outside}\n", encoding="utf-8")
        (self.project / "paper.tex").write_text(
            "\\documentclass{article}\n\\usepackage{amsmath, preamble}\n\\usepackage{../outside}\n\\begin{document}\n"
            "\\section{A}\n\\begin{thm}\\label{t} T.\\end{thm}\n\\begin{lem} L.\\end{lem}\n"
            "\\begin{proof} By \\ref{t}.\\end{proof}\n\\end{document}\n", encoding="utf-8")
        files = texfile.read_project(self.project / "paper.tex")
        self.assertEqual(sorted(files), ["paper.tex", "preamble.sty"])  # paquet du projet ; jamais hors du dossier
        structure, text = texstructure.from_files(files, "paper.tex")
        nodes = structure["nodes"]
        self.assertEqual([n["label"] for n in nodes], ["Theorem 1.1", "Lemma 1.2"])
        self.assertEqual(nodes[1]["uses"], [nodes[0]["id"]])
        self.assertNotIn("pre@x", text)  # du paquet, seulement ses déclarations d'énoncés

    def test_stable_ids_follow_labels(self):
        structure = texfile.stable_ids(texstructure.extract(ARTICLE))
        ids = [n["id"] for n in structure["nodes"]]
        self.assertEqual(ids, ["tex-lbl-lem:a", "tex-lbl-lem:unused", "tex-lbl-thm:main", "tex-lbl-prop:b"])
        lemma = structure["nodes"][0]
        self.assertEqual(lemma["usedBy"], ["tex-lbl-thm:main"])
        self.assertEqual(lemma["proofs"], ["tex-lbl-lem:a-proof-1"])
        self.assertEqual(structure["labels"]["lem:a"], "tex-lbl-lem:a")
        # un énoncé ajouté avant : mêmes identifiants pour les énoncés qui ont un \label
        shifted = ARTICLE.replace(r"\section{Results}", "\\section{Results}\n\\begin{lemma}New.\\end{lemma}")
        self.assertEqual([n["id"] for n in texfile.stable_ids(texstructure.extract(shifted))["nodes"]][1:], ids)

    def test_book_numbered_by_chapter(self):
        structure = texstructure.extract(BOOK)
        self.assertTrue(structure["book"])
        self.assertEqual([(s["title"], s["level"]) for s in structure["toc"]],
                         [("1. First", 0), ("1.1. Start", 1), ("2. Second", 0), ("2.1. Next", 1), ("A. Extra", 0), ("A.1. More", 1)])
        self.assertEqual([n["label"] for n in structure["nodes"]], ["Lemma 1.1.1", "Theorem 2.1.1", "Lemma A.1.1"])
        self.assertFalse(texstructure.extract(ARTICLE)["book"])
        self.assertEqual(texstructure.extract(ARTICLE)["toc"][0]["title"], "1. Results")  # article : inchangé

    def test_changed_text_tracks_lost_notes(self):
        """Texte modifié : les notes qui ont perdu leur place (énoncé sans \\label réécrit, passage absent du nouveau PDF)
        sont signalées avec le contexte de la compilation où elles l'avaient, gardé jusqu'à ce qu'elles soient replacées
        (plusieurs recompilations entre-temps) ; « adapte mes notes » joint cette source et ces notes seulement."""
        from tests.test_localpdf import make_pdf
        from app import ai
        unlabelled = ARTICLE.replace(r"\begin{lemma}\label{lem:a}", r"\begin{lemma}")
        (self.project / "main.tex").write_text(unlabelled, encoding="utf-8")
        (self.project / "main.pdf").write_bytes(make_pdf(["Averages on the sphere", "Lemma 1.1. Lemma A."]))
        with mock.patch.object(texfile, "find_tool", lambda name: None):
            paper = texfile.import_tex(self.project / "main.tex")["paper"]
            pid = paper["id"]
            folder = library.paper_dir(pid)
            lemma = next(n["id"] for n in library.load_structure(pid)["nodes"] if n["label"] == "Lemma 2.1")
            self.assertTrue(lemma.startswith("tex-txt-lemma-"))
            # sans note : rien de gardé, rien à signaler
            (self.project / "main.tex").write_text(unlabelled.replace("Unused.", "Unused, really."), encoding="utf-8")
            self.assertNotIn("notesToCheck", texfile.recompile(pid)["report"])
            self.assertFalse((folder / texfile.PREVIOUS_SOURCE).exists())
            note = annotations.create(pid, "block", target={"id": lemma}, note="Voir la preuve de Knuth.", state="review")
            annotations.create(pid, "block", target={"id": "tex-lbl-prop:b"}, note="Toujours en place.")
            annotations.create(pid, "block", target={"id": "tex-lbl-lem:unused"}, state="understood")  # état seul
            annotations.create(pid, "general", note="Fiche.")
            kept = annotations.create(pid, "highlight", target={"pdf": {"page": 1, "start": 0, "endPage": 1, "end": 8}},
                                      quote="Averages on the", color="yellow")
            gone = annotations.create(pid, "highlight", target={"pdf": {"page": 1, "start": 0, "endPage": 1, "end": 8}},
                                      quote="A sentence that is gone", color="green")
            # même texte : rien à signaler
            self.assertNotIn("notesToCheck", texfile.recompile(pid)["report"])
            self.assertFalse((folder / texfile.PREVIOUS_SOURCE).exists())
            # texte de l'énoncé modifié : sa note et le passage absent du PDF ont perdu leur place
            (self.project / "main.tex").write_text(unlabelled.replace("Lemma A.", "Lemma A, rewritten."), encoding="utf-8")
            self.assertEqual(texfile.recompile(pid)["report"]["notesToCheck"], 2)
            records = texfile.lost_notes(folder)
            self.assertEqual(set(records), {note["uid"], gone["uid"]})
            self.assertEqual(records[note["uid"]], {"on": "statement", "label": "Lemma 2.1", "statement": "Lemma A.", "page": None}
                             | {"page": records[note["uid"]]["page"]})
            # nouvelle modification avant l'adaptation : le contexte d'origine reste, la source précédente est la dernière
            # remplacée (celle que l'IA compare à la nouvelle)
            (self.project / "main.tex").write_text(unlabelled.replace("Lemma A.", "Lemma A, rewritten twice."), encoding="utf-8")
            self.assertEqual(texfile.recompile(pid)["report"]["notesToCheck"], 2)
            # PDF illisible : les passages déjà perdus restent signalés, les autres ne sont pas comptés
            records = texfile.lost_notes(folder)
            unreadable = lambda: None
            self.assertTrue(texfile._lost(gone, set(), unreadable, records))
            self.assertFalse(texfile._lost(kept, set(), unreadable, records))
        self.assertIn("Lemma A, rewritten.",(folder / texfile.PREVIOUS_SOURCE).read_text(encoding="utf-8"))
        self.assertEqual(texfile.lost_notes(folder)[note["uid"]]["statement"], "Lemma A.")
        self.assertFalse(any(kept["uid"] in texfile.lost_notes(folder) for _ in [0]))
        self.assertEqual(texfile.report(pid)["notesToCheck"], 2)
        paper = db.get_paper(pid)
        structure = library.load_structure(pid)
        _, prompt = ai.build_prompt(paper, structure, "ask", question="Adapte mes notes à la nouvelle compilation.", language="fr")
        self.assertIn(ai.TEX_ADAPT_PROMPT, prompt)
        previous = prompt[prompt.index('<previous_version version="previous compilation">'):prompt.index("</previous_version>")]
        self.assertIn("Lemma A, rewritten.", previous)
        self.assertNotIn("rewritten twice", previous)
        listing = prompt[prompt.index("<previous_annotations"):prompt.index("</previous_annotations>")]
        self.assertIn(f'id="{note["id"]}" kind="block" on="statement" label="Lemma 2.1"', listing)
        self.assertIn("<statement>Lemma A.</statement>", listing)
        self.assertIn("A sentence that is gone", listing)
        for absent in ("Fiche.", "Toujours en place.", "Averages on the", 'state="understood"'):
            self.assertNotIn(absent, listing)
        # question ordinaire, ou qui parle de compiler sans demander d'adapter : aucun des deux blocs
        for question in ("Que dit le lemme 2.1 ?", "Peux-tu compiler la liste des lemmes ?"):
            _, ordinary = ai.build_prompt(paper, structure, "ask", question=question, language="fr")
            self.assertNotIn("<previous_version", ordinary)
        _, again = ai.build_prompt(paper, structure, "ask", question="Reprends mes notes de la compilation précédente.", language="fr")
        self.assertIn(ai.TEX_ADAPT_PROMPT, again)
        # note remplacée (supprimée) : plus comptée ; remise par « Annuler » (même uid) : de nouveau comptée
        annotations.delete(note["id"])
        self.assertEqual(texfile.report(pid)["notesToCheck"], 1)
        response = self.client.post(f"/api/papers/{pid}/annotations", json={
            "kind": "block", "target": {"id": lemma}, "note": note["note"], "state": "review", "uid": note["uid"],
            "created_at": note["created_at"]})
        self.assertEqual((response.json()["uid"], response.json()["created_at"]), (note["uid"], note["created_at"]))
        self.assertEqual(texfile.report(pid)["notesToCheck"], 2)
        # toutes replacées : plus de message ni d'adaptation
        annotations.delete(response.json()["id"])
        annotations.delete(gone["id"])
        self.assertNotIn("notesToCheck", texfile.report(pid))
        self.assertIsNone(ai._previous_compilation(paper))
        # article arXiv : la compilation précédente n'a pas de sens
        self.assertIsNone(ai._previous_compilation({**paper, "source": "arxiv-html"}))

    def test_compile_wording_only_for_tex_adaptation(self):
        from app import ai
        for question in ("Convert my notes to LaTeX so I can compile them.", "Compile my notes and copy them into a summary.",
                         "Copy my highlights into a compiled list."):
            self.assertFalse(ai.asks_adaptation(question), question)
            self.assertFalse(ai.asks_adaptation(question, tex=True), question)
        self.assertTrue(ai.asks_adaptation("Adapte mes notes après la recompilation.", tex=True))
        self.assertTrue(ai.asks_adaptation("Reprends mes notes de la compilation précédente.", tex=True))
        self.assertFalse(ai.asks_adaptation("Reprends mes notes de la compilation précédente."))
        self.assertTrue(ai.asks_adaptation("Adapte mes notes à la nouvelle compilation."))

    def test_main_file_accepts_documentstyle(self):
        old = self.tmp / "old.tex"
        old.write_text(r"\documentstyle[12pt]{article}\begin{document}x\end{document}")
        self.assertEqual(texfile.main_file(old), old.resolve())

    def test_rejects_non_main_files(self):
        with self.assertRaises(texfile.TexError):
            texfile.main_file(self.project / "sections" / "intro.tex")
        with self.assertRaises(texfile.TexError):
            texfile.main_file(self.tmp / "bib" / "refs.bib")
        response = self.client.post("/api/papers/tex", json={"path": str(self.project / "sections" / "intro.tex")})
        self.assertEqual(response.status_code, 400)

    def test_without_tex_reads_pdf_next_to_file(self):
        from tests.test_localpdf import make_pdf
        (self.project / "main.pdf").write_bytes(make_pdf(["Averages on the sphere", "Lemma 1.1. Lemma A."]))
        with mock.patch.object(texfile, "find_tool", lambda name: None):
            result = texfile.import_tex(self.project / "main.tex")
        self.assertEqual(result["report"]["pdfFrom"], "existing")
        paper = result["paper"]
        self.assertEqual((paper["source"], paper["title"], paper["arxiv_id"]), ("local-tex", "Averages on the sphere", ""))
        self.assertEqual(result["report"]["missingBibs"], ["refs.bib"])
        (self.project / "main.pdf").unlink()
        with mock.patch.object(texfile, "find_tool", lambda name: None):
            again = texfile.recompile(paper["id"])
        self.assertFalse(again["report"]["pdf"])  # ni TeX ni PDF : l'article reste (PDF précédent)
        self.assertTrue((library.paper_dir(paper["id"]) / "paper.pdf").exists())
        # corrigés à la main : titre et auteurs gardés aux compilations suivantes
        self.client.put(f"/api/papers/{paper['id']}/meta", json={"title": "Better title", "authors": ["A. B."]})
        (self.project / "main.pdf").write_bytes(make_pdf(["x"]))
        with mock.patch.object(texfile, "find_tool", lambda name: None):
            texfile.recompile(paper["id"])
        self.assertEqual(db.get_paper(paper["id"])["title"], "Better title")
        # rien à mettre à jour depuis arXiv
        self.assertEqual(self.client.post(f"/api/papers/{paper['id']}/refresh", json={}).status_code, 400)

    @unittest.skipUnless(HAS_TEX, "TeX n'est pas installé")
    def test_compile_missing_bib_then_chosen(self):
        response = self.client.post("/api/papers/tex", json={"path": str(self.project / "main.tex")})
        job = response.json()["job"]
        state = self.wait(job)
        report = state["result"]["report"]
        self.assertTrue(report["pdf"])
        self.assertEqual(report["missingBibs"], ["refs.bib"])
        self.assertEqual(report["undefinedRefs"], ["lem:trace"])
        self.assertEqual((report["statements"], report["withoutProof"]), (4, 2))
        self.client.post(f"/api/papers/{job}/bib", json={"name": "refs.bib", "path": str(self.tmp / "bib" / "refs.bib")})
        report = self.wait(job)["result"]["report"]
        self.assertEqual((report["missingBibs"], report["undefinedCites"]), ([], []))
        self.assertEqual(report["bibs"][0]["entries"], 1)
        self.assertEqual(self.client.get(f"/api/papers/{job}/texfile").json()["report"]["bibs"][0]["name"], "refs.bib")
        structure = self.client.get(f"/api/papers/{job}").json()["structure"]
        self.assertEqual(structure["nodes"][0]["id"], "tex-lbl-lem:a")
        self.assertEqual(structure["nodes"][0]["page"], 1)
        self.assertNotIn("main.aux", [p.name for p in self.project.iterdir()])  # rien d'écrit chez l'utilisateur

    def wait(self, job):
        for _ in range(600):
            state = self.client.get(f"/api/tex/job/{job}").json()
            if not state["running"]:
                return state
            time.sleep(0.2)
        self.fail("compilation trop longue")

    def test_relocated_highlight(self):
        db.save_paper({"id": "tex-0", "arxiv_id": "", "version": None, "title": "T", "authors": [], "abstract": "", "categories": [],
                       "primary_category": "", "published": None, "updated": None, "doi": None, "journal_ref": None,
                       "comment": "", "source": "local-tex", "in_library": 1})
        item = annotations.create("tex-0", "highlight", {"pdf": {"page": 1, "start": 0, "endPage": 1, "end": 5}}, quote="Lemma")
        span = {"page": 2, "start": 10, "endPage": 2, "end": 15}
        self.assertEqual(self.client.put(f"/api/annotations/{item['id']}", json={"pdf": span}).json()["target"]["pdf"], span)
        self.assertEqual(self.client.put(f"/api/annotations/{item['id']}", json={"pdf": {"page": "x"}}).status_code, 400)


    def test_frontmatter_chapters_unnumbered(self):
        book = BOOK.replace(r"\begin{document}", "\\begin{document}\n\\frontmatter\n\\chapter{Preface}\n\\mainmatter")
        structure = texstructure.extract(book)
        self.assertEqual([s["title"] for s in structure["toc"]][:3], ["Preface", "1. First", "1.1. Start"])
        self.assertEqual(structure["nodes"][0]["label"], "Lemma 1.1.1")
        self.assertIn("appendix.A", next(s for s in structure["toc"] if s["title"] == "A. Extra")["anchors"])

    def test_busy_and_bad_pdf(self):
        self.assertTrue(texfile.start("tex-busy", time.sleep, 0.5))
        self.assertFalse(texfile.start("tex-busy", time.sleep, 0))  # déjà en cours : refusée
        with self.assertRaises(texfile.TexError):
            texfile.import_tex(self.project / "main.tex", pdf=self.tmp / "bib" / "refs.bib")

    @unittest.skipUnless(HAS_TEX, "TeX n'est pas installé")
    def test_include_in_subfolder_and_renamed_bib(self):
        (self.project / "chapters").mkdir()
        (self.project / "chapters" / "one.tex").write_text("\\section{One}\nSee \\cite{knuth}.\n", encoding="utf-8")
        (self.project / "main.tex").write_text(ARTICLE.replace("\\input{sections/intro}", "\\include{chapters/one}"), encoding="utf-8")
        renamed = self.tmp / "bib" / "references.bib"
        renamed.write_text(BIB, encoding="utf-8")
        result = texfile.import_tex(self.project / "main.tex")
        self.assertTrue(result["report"]["pdf"])
        self.assertEqual(result["report"]["missingBibs"], ["refs.bib"])
        report = texfile.choose_bib(result["paper"]["id"], "refs.bib", renamed)["report"]
        self.assertEqual((report["missingBibs"], report["undefinedCites"]), ([], []))


    def test_second_audit_structure(self):
        # \input sans accolades, preuve dans une preuve, compteur numéroté dans un théorème
        (self.project / "sections" / "a.tex").write_text("\\begin{theorem}\\label{t:in}In a file.\\end{theorem}\n", encoding="utf-8")
        text = ARTICLE.replace("\\input{sections/intro}", "\\input{sections/intro}\n\\section{S}\n\\input sections/a")
        (self.project / "main.tex").write_text(text, encoding="utf-8")
        files = texfile.read_project(self.project / "main.tex")
        self.assertIn("sections/a.tex", files)
        source = r"""\documentclass{amsart}\newtheorem{theorem}{Theorem}[section]\newtheorem{claim}{Claim}[theorem]
\begin{document}\section{A}\begin{theorem}T\end{theorem}\begin{proof}\begin{claim}c\end{claim}\begin{proof}pc\end{proof}
\begin{claim}d\end{claim}\end{proof}\end{document}"""
        nodes = texstructure.extract(source)["nodes"]
        self.assertEqual([(n["label"], len(n["proofs"])) for n in nodes], [("Theorem 1.1", 1), ("Claim 1.1.1", 1), ("Claim 1.1.2", 0)])

    def test_unlabeled_statements_keep_their_notes(self):
        ids = [n["id"] for n in texfile.stable_ids(texstructure.extract(BOOK))["nodes"]]
        shifted = BOOK.replace(r"\section{Next}", "\\section{Next}\n\\begin{lemma}Inserted.\\end{lemma}")
        new = [n["id"] for n in texfile.stable_ids(texstructure.extract(shifted))["nodes"]]
        self.assertTrue(set(ids) <= set(new))  # l'énoncé sans \label (« Theorem B ») garde son identifiant
        self.assertTrue(any(i.startswith("tex-txt-theorem-") for i in ids))

    def test_aux_numbers_and_anchors(self):
        structure = texstructure.extract(ARTICLE.replace("No proof.", "No proof \\begin{equation}x\\label{eq:x}\\end{equation}"))
        out = self.tmp / "out"
        out.mkdir()
        (out / "main.aux").write_text("\\newlabel{lem:a}{{2.1}{1}{}{theorem.2.1}{}}\n\\newlabel{prop:b}{{2.7}{2}{}{theorem.2.7}{}}\n"
                                      "\\newlabel{eq:x}{{2.1}{2}{}{equation.2.1}{}}\n\\newlabel{prop:b@cref}{{[proposition][7][2]2.7}{[1][2][]2}}\n")
        texfile.apply_aux(structure, out)
        nodes = {n["label"]: n for n in structure["nodes"]}
        self.assertIn("Proposition 2.7", nodes)  # numéro imprimé par LaTeX
        self.assertEqual(nodes["Proposition 2.7"]["anchors"][0], "theorem.2.7")
        self.assertEqual(structure["equations"]["eq:x"], {"label": "(2.1)", "owner": structure["labels"]["prop:b"], "anchors": ["equation.2.1"]})

    def test_stale_aux_of_a_renamed_file_ignored(self):
        out = self.tmp / "out"
        (out / "parts").mkdir(parents=True)
        files = {"main.aux": "\\relax\n\\@input{parts/new.aux}\n\\newlabel{end}{{3}{2}{}{section.3}{}}\n",
                 "parts/new.aux": "\\newlabel{lem:a}{{2.1}{1}{}{theorem.2.1}{}}\n",
                 "results.aux": "\\newlabel{lem:a}{{1.1}{1}{}{theorem.1.1}{}}\n"}  # fichier renommé depuis
        for name, text in files.items():
            (out / name).write_text(text, encoding="utf-8", newline="\n")
        labels = texfile.aux_labels(out, "main")
        self.assertEqual(labels, {"lem:a": ("2.1", "theorem.2.1"), "end": ("3", "section.3")})
        self.assertIn("lem:a", texfile.aux_labels(out, "absent"))  # sans le .aux principal : tous, comme avant

    def test_aux_item_labels_do_not_renumber_the_statement(self):
        r"""\label d'un \item dans un énoncé (« (2) » de la liste) : jamais le numéro de l'énoncé."""
        source = r"""\documentclass{amsart}\newtheorem{thm}{Theorem}[section]
\begin{document}\section{A}\begin{thm}\label{t:main} Two claims:
\begin{enumerate}\item\label{One} first;\item\label{Two} second.\end{enumerate}
\end{thm}\begin{thm}\begin{itemize}\item no own label\end{itemize}\label{t:after}\end{thm}\end{document}"""
        structure = texstructure.extract(source)
        self.assertEqual(structure["itemLabels"], ["One", "Two"])
        self.assertEqual(structure["labels"]["Two"], structure["labels"]["t:main"])  # toujours rattachés à l'énoncé
        for node in structure["nodes"]:
            node["anchors"] = ["x"]
        out = self.tmp / "out"
        out.mkdir()
        (out / "main.aux").write_text("\\newlabel{t:main}{{1.1}{1}{}{thm.1.1}{}}\n\\newlabel{One}{{1}{1}{}{Item.1}{}}\n"
                                      "\\newlabel{Two}{{2}{1}{}{Item.2}{}}\n\\newlabel{t:after}{{1.2}{1}{}{thm.1.2}{}}\n")
        texfile.apply_aux(structure, out)
        self.assertEqual([(n["label"], n["anchors"][0]) for n in structure["nodes"]],
                         [("Theorem 1.1", "thm.1.1"), ("Theorem 1.2", "thm.1.2")])

    def test_biblatex_and_page_search(self):
        bbl = r"""\refsection{0}\entry{knuth}{book}{}\name{author}{1}{}{{{hash=a}{family={Knuth}, familyi={K\bibinitperiod}, given={Donald}, giveni={D\bibinitperiod}}}}
\field{title}{The {\TeX}book}\field{year}{1984}\field{labelalpha}{Knu84}\verb{doi}
\verb 10.1000/xyz
\endverb
\endentry"""
        entries = texstructure.bibliography(bbl)
        self.assertEqual((entries[0]["id"], entries[0]["label"], entries[0]["doi"]), ("bib.knuth", "Knu84", "10.1000/xyz"))
        self.assertIn("Donald Knuth", entries[0]["text"])
        texts = ["Contents 1. Intro 2. Results 3. Proofs", "we prove Theorem 2.1. later", "1. Intro text", "Deﬁnition 2.1. A thing"]
        import unicodedata  # texte des pages normalisé par locate_pages : ligatures défaites
        self.assertEqual(texstructure._search([unicodedata.normalize("NFKC", t) for t in texts], {"label": "Definition 2.1"}), 4)
        self.assertEqual(texstructure._search(texts, {"label": "Theorem 2.1"}, start=3), 2)  # plus loin rien : avant
        self.assertEqual(texstructure._contents_pages(texts, [{"title": "1. Intro"}, {"title": "2. Results"}, {"title": "3. Proofs"}]), {1})

    def test_ai_tex_context_and_export_order(self):
        from app import ai, export
        structure = texfile.stable_ids(texstructure.extract(ARTICLE))
        context = ai._tex_context(structure)
        self.assertIn("lem:a = Lemma 1.1", context)
        db.save_paper({"id": "tex-x", "arxiv_id": "", "version": None, "title": "T", "authors": [], "abstract": "", "categories": [],
                       "primary_category": "", "published": None, "updated": None, "doi": None, "journal_ref": None, "comment": "",
                       "source": "local-tex", "in_library": 1})
        folder = library.paper_dir("tex-x")
        folder.mkdir(parents=True)
        import json
        (folder / "structure.json").write_text(json.dumps(structure))
        annotations.create("tex-x", "block", {"id": "tex-lbl-thm:main"}, note="on the theorem")
        annotations.create("tex-x", "block", {"id": "tex-lbl-lem:a"}, note="on the lemma")
        markdown = export.paper_markdown("tex-x", "en") if hasattr(export, "paper_markdown") else None
        if markdown:
            self.assertLess(markdown.index("on the lemma"), markdown.index("on the theorem"))  # ordre du document


    def test_implicit_dependencies(self):
        # les quatre tournures d'un vrai article : phrase qui précède un corollaire sans preuve, « by applying the
        # above », « the above lemma » dans le texte courant qui obtient une équation, corollaire juste après un lemme
        source = r"""\documentclass{amsart}\newtheorem{lemma}{Lemma}[section]\newtheorem{corollary}[lemma]{Corollary}
\newtheorem{theorem}[lemma]{Theorem}
\begin{document}\section{A}
\begin{lemma}We have \begin{equation}\label{eq:a} a = 1. \end{equation}\end{lemma}
\begin{proof}Clear.\end{proof}
The following corollary is a consequence of~\eqref{eq:a}.
\begin{corollary}\label{cor:a}So $a^2 = 1$.\end{corollary}
\begin{lemma}A general kernel identity.\end{lemma}
\begin{proof}Compute.\end{proof}
By applying the above to $P$ we get
\begin{equation}\label{eq:b} P = Q. \end{equation}
\begin{lemma}A Taylor identity.\end{lemma}

\begin{corollary}[{\cite[Corollary 2.7]{F}}]A consequence.\end{corollary}
From \eqref{eq:b} and the above lemma, we get
\begin{equation}\label{eq:c} R = S. \end{equation}
\begin{theorem}Main.\end{theorem}
\begin{proof}By \eqref{eq:b} and \eqref{eq:c}.\end{proof}
\end{document}"""
        structure = texstructure.extract(source)
        nodes = {n["label"]: n for n in structure["nodes"]}
        ids = {n["id"]: n["label"] for n in structure["nodes"]}
        used = lambda label: sorted(ids[u] for u in nodes[label]["usedBy"])  # noqa: E731
        self.assertEqual(used("Lemma 1.1"), ["Corollary 1.2"])
        self.assertTrue(nodes["Corollary 1.2"]["justifiedBy"])     # plus « preuve non trouvée »
        self.assertEqual(used("Lemma 1.3"), ["Theorem 1.6"])         # « by applying the above »
        self.assertEqual(used("Lemma 1.4"), ["Corollary 1.5", "Theorem 1.6"])  # corollaire qui suit ; « the above lemma »
        self.assertIn(ids[nodes["Lemma 1.4"]["id"]], [ids[u] for u in nodes["Theorem 1.6"]["weakUses"]])


    def test_bilingual_title_void_macro_and_greek_labels(self):
        from app.texsource import analyze_text
        source = r"""\documentclass{article}\newcommand{\comment}[1]{}
\title{Fubini\textendash Study forms \bigbreak \Large \textit{Formes de Fubini\textendash Study}}
\author{A. One, B. Two}
\comment{\author{A. One}\begin{theorem}Hidden.\end{theorem}}
\newtheorem{theorem}{Theorem}
\begin{document}\begin{enumerate}[label = (\greek*)]\item x\end{enumerate}\end{document}"""
        title, authors, _ = texfile._meta(texstructure.strip_hidden(source), "x")
        self.assertEqual((title, authors), ("Fubini–Study forms", ["A. One", "B. Two"]))
        self.assertEqual(texstructure.extract(source)["nodes"], [])  # énoncé dans \comment{…} : pas imprimé
        self.assertEqual(analyze_text(source)["enumerate"], [["(", "α", ")"]])


    def test_amsrefs_bibliography(self):
        bbl = r"""\begin{bibdiv}\begin{biblist}
\bib{BMMP14}{article}{
      author={Barron, T.},
      author={Ma, X.},
       title={Semi-classical properties of {B}erezin-{T}oeplitz operators},
     journal={J. Math. Phys.},
      volume={55},
        date={2014},
         doi={10.1063/1.4870869},
}
\end{biblist}\end{bibdiv}"""
        entry = texstructure.bibliography(bbl)[0]
        self.assertEqual((entry["id"], entry["label"], entry["doi"]), ("bib.BMMP14", "1", "10.1063/1.4870869"))
        self.assertEqual(entry["text"], "Barron, T., Ma, X., Semi-classical properties of Berezin-Toeplitz operators, J. Math. Phys., 55, 2014")


if __name__ == "__main__":
    unittest.main()
