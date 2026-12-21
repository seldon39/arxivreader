"""Corrections de l'audit des pages (navigateur) : fonctions pures de static/js essayées dans Node (si présent)."""

import json
import pathlib
import re
import shutil
import subprocess
import unittest

from tests import jsfunction

ROOT = pathlib.Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("node"), "Node absent")
class Proposals(unittest.TestCase):
    ANSWER = 'Voici.\\n```annotations\\n[{\\"delete\\": 3}, {\\"quote\\": \\"x\\"}]\\n```'

    def parse(self, options=""):
        source = "\n".join(jsfunction.source_of("ai.js", name) for name in ("repairLatex", "parseProposals"))
        return node(f'{source}\nconsole.log(JSON.stringify(parseProposals("{self.ANSWER}"{options}).items));')

    def test_deletion_only_for_an_ask_exchange(self):
        self.assertEqual(self.parse(), [{"quote": "x"}])
        self.assertEqual(self.parse(", {deletions: false}"), [{"quote": "x"}])
        self.assertEqual(self.parse(", {deletions: true}"), [{"delete": 3}, {"quote": "x"}])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class ImperfectProposals(unittest.TestCase):
    """Propositions au JSON imparfait : barres LaTeX simples réparées, ``` dans une note, bloc illisible signalé."""

    def parse(self, answers):
        source = "\n".join(jsfunction.source_of("ai.js", name) for name in ("repairLatex", "parseProposals"))
        return node_stdin(f"{source}\nconsole.log(JSON.stringify({json.dumps(answers)}.map((a) => parseProposals(a))));")

    def block(self, note, after=""):
        return 'Voici.\n```annotations\n[{"quote": "x", "note": "' + note + '"}]\n```' + after

    def test_latex_backslashes(self):
        cases = {  # note telle que le modèle l'écrit → note lue
            r"on $\mathbb{C}^n$": r"on $\mathbb{C}^n$",
            r"$\frac{a}{b} \to 0$, $\beta \neq \nabla$, $\text{x} \rho$": r"$\frac{a}{b} \to 0$, $\beta \neq \nabla$, $\text{x} \rho$",
            r"$\\frac{1}{2} \\to$": r"$\frac{1}{2} \to$",          # déjà doublées
            r"one\nThen\n\nnot: a \"b\" é": "one\nThen\n\nnot: a \"b\" é",  # vrais échappements
            r"Si $x$ :\ni) a\nii) $\nu$\ne.g. b": "Si $x$ :\ni) a\nii) $\\nu$\ne.g. b",  # \n hors d'une formule : à la ligne
            r"$\tan x \nleq \rVert$\tfin": "$\\tan x \\nleq \\rVert$\tfin",
        }
        result = self.parse([self.block(note) for note in cases])
        self.assertEqual([r["items"][0]["note"] for r in result], list(cases.values()))

    def test_fence_in_a_note_and_unreadable_block(self):
        fenced, inline, broken, open_, empty = self.parse([
            self.block(r"```python\nx\n```", "\nFin."), 'A\n```annotations\n[{"quote": "x"}]``` B',
            "A\n```annotations\n[{,}]\n```\nB", 'A\n```annotations\n[{"quote": "x', "A\n```annotations\n```\nB"])
        self.assertEqual(fenced, {"text": "Voici.\nFin.", "items": [{"quote": "x", "note": "```python\nx\n```"}]})
        self.assertEqual(inline, {"text": "A B", "items": [{"quote": "x"}]})
        self.assertEqual(broken, {"text": "A\nB", "items": [], "unreadable": True})
        self.assertEqual(open_, {"text": "A", "items": [], "unreadable": True})
        self.assertEqual(empty, {"text": "A\nB", "items": [], "unreadable": False})


@unittest.skipUnless(shutil.which("node"), "Node absent")
class LiveAnswerTail(unittest.TestCase):
    """Rendu progressif : un paragraphe déjà mis en forme n'est pas redessiné dans la queue quand le bloc
    ```annotations``` qui le suit commence (le texte visible raccourcit d'un bloc)."""

    def test_paragraph_not_repeated_when_annotations_start(self):
        script = "\n".join([
            "const h = (tag, attrs) => ({ tag, attrs, innerHTML: '', before(node) { shown.push(node.innerHTML); } });",
            "const shown = [], markdownToHtml = (text) => text, addCopyButtons = () => {}, typesetTex = () => {};",
            "const CONTINUED = /^[ \\t]{2,}\\S/;",
            jsfunction.source_of("ai.js", "repairLatex"),
            jsfunction.source_of("ai.js", "parseProposals"), jsfunction.source_of("ai.js", "splitBlocks"),
            jsfunction.lines_of("ai.js", "class LiveAnswer", "}"),
            "const live = new LiveAnswer({ append() {} }, null);",
            "const steps = ['Intro $x$.\\n\\n```annot', 'Intro $x$.\\n\\n```annotations\\n[{\\\"quote\\\": \\\"a\\\"']",
            "const tails = steps.map((text) => { live.update(text, false); return live.tail.innerHTML; });",
            "console.log(JSON.stringify({ shown, tails }));"])
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        result = json.loads(done.stdout)
        self.assertEqual(result["shown"], ["Intro $x$."])  # mis en forme une fois
        self.assertEqual(result["tails"], ["```annot", ""])  # puis plus rien dessous (avant : « Intro $x$. » brut)


@unittest.skipUnless(shutil.which("node"), "Node absent")
class BookPolling(unittest.TestCase):
    """pollJobs et reloadExchanges de ai.js, avec de faux objets aussi stricts que les vrais pour ce qu'ils touchent."""

    SCRIPT = """
const ERROR_KEYS = {}, SECTIONS = "@sections";
const t = (key) => key, toast = (message) => toasts.push(message), toasts = [], timers = [];
const setTimeout = (fn) => { timers.push(fn); return timers.length; };
%(constants)s
class Assistant {
%(reload)s
%(poll)s
}
let reads = 0;
const api = {
  aiBook: async () => ({ summary: { phase: "done", elapsed: 5, chapters: [] } }),
  aiExchanges: async () => { if (++reads === 1) throw new Error("réseau"); return [{ id: 1 }]; },
};
const a = new Assistant();
Object.assign(a, { paper: { id: "p" }, exchanges: [], running: null, pending: {}, docPending: {}, positions: {}, isArticle: false,
  tb: (key) => key, onChange() {}, destroyed: false, jobsStamp: 0,
  jobs: { summary: { phase: "synthesis", elapsed: 1, chapters: [] } } });
a.pollJobs();
const out = {};
await timers.shift()();                       // relevé : la liste des échanges échoue
out.afterFailure = { toasts: toasts.length, jobs: a.jobs.summary.phase, retry: timers.length, exchanges: a.exchanges.length };
if (timers.length) await timers.shift()();    // relevé suivant : la liste est relue
out.afterRetry = { toasts: toasts.length, jobs: a.jobs.summary.phase, retry: timers.length, exchanges: a.exchanges.length };
console.log(JSON.stringify(out));
"""

    def test_failed_reload_is_retried_and_the_end_is_announced_once(self):
        code = self.SCRIPT % {
            "constants": jsfunction.lines_of("ai.js", "const BOOK_TASKS", "const duration"),
            "reload": jsfunction.method_source("ai.js", "reloadExchanges"),
            "poll": jsfunction.method_source("ai.js", "pollJobs"),
        }
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
        result = json.loads(done.stdout)
        self.assertEqual(result["afterFailure"], {"toasts": 0, "jobs": "synthesis", "retry": 1, "exchanges": 0})
        self.assertEqual(result["afterRetry"], {"toasts": 1, "jobs": "done", "retry": 0, "exchanges": 1})


@unittest.skipUnless(shutil.which("node"), "Node absent")
class ReaderClosing(unittest.TestCase):
    """Une minuterie de défilement armée avant la fermeture du lecteur ne doit pas écraser la position enregistrée."""

    SCRIPT = """
const scrollY = 0, CSS = { escape: (s) => s }, encodePosition = (id, offset) => id + "@" + offset;
class Reader {
%(scroll)s
}
const saved = [];
const anchor = { id: "S1", closest: () => null, getBoundingClientRect: () => ({ top: 0 }) };
const reader = Object.assign(new Reader(), {
  destroyed: %(destroyed)s, pdfMode: false, article: { classList: { contains: () => false } }, proofBar: { hidden: false },
  currentAnchor: () => anchor, viewTop: () => 0, tocLinks: new Map(), anchors: [], followStatementsChapter() {},
  panel: { querySelectorAll: () => [], querySelector: () => null }, proofOwner: () => null, showProofBar() {},
  savePosition: (place) => saved.push(place),
});
reader.onScroll();
console.log(JSON.stringify(saved));
"""

    def saved(self, destroyed):
        code = self.SCRIPT % {"scroll": jsfunction.method_source("reader.js", "onScroll"), "destroyed": destroyed}
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_late_scroll_timer_saves_nothing_after_destroy(self):
        self.assertEqual(self.saved("false"), ["S1@24"])  # témoin : un lecteur ouvert enregistre
        self.assertEqual(self.saved("true"), [])

    def test_destroy_cuts_the_saver(self):
        text = jsfunction.method_source("reader.js", "destroy")
        self.assertLess(text.index("this.positionSaver?.flush();"), text.index("this.savePosition = () => {};"))


def node(code):
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "Node absent")
class CheckPage(unittest.TestCase):
    def test_page_left_during_the_report_is_not_drawn(self):
        code = """
const api = { checkReport: async () => ({ text: "rapport" }) }, t = (key) => key, toast = () => {}, toastError = () => {}, copyFromMenu = () => {};
const h = (tag, props, ...kids) => ({ tag, append() {} });
%s
const drawn = [];
const view = { replaceChildren: (page) => drawn.push(page) };
await renderCheck(view, () => false);
const left = drawn.length;
await renderCheck(view, () => true);
await renderCheck(view);
console.log(JSON.stringify([left, drawn.length]));
""" % jsfunction.source_of("check.js", "renderCheck")
        self.assertEqual(node(code), [0, 2])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class ContextMenuFocus(unittest.TestCase):
    """contextMenuAt de bookmarks.js : le focus revient à l'élément qui avait ouvert le menu (Échap, choix), pas après un clic ailleurs."""

    SCRIPT = """
const log = [];
const opener = { focus: () => log.push("focus opener") };
let outside = null;
const element = (tag, props, kids) => {
  const el = { tag, props, kids, handlers: {}, style: {}, offsetWidth: 10, offsetHeight: 10, remove() {}, contains: () => false,
    addEventListener(name, fn) { this.handlers[name] = fn; }, querySelector: () => ({ focus: () => log.push("focus first") }) };
  return el;
};
const h = (tag, props, kids) => element(tag, props, kids);
globalThis.document = { activeElement: opener, body: { append() {} }, removeEventListener() {},
  addEventListener: (name, fn) => { outside = fn; } };
globalThis.innerWidth = 800; globalThis.innerHeight = 600;
globalThis.setTimeout = (fn) => fn();
let closeMenu = null;
%(source)s
let menu = null;
const open = () => {
  const appended = [];
  document.body.append = (el) => appended.push(el);
  contextMenuAt({ left: 1, top: 1 }, [["a", () => log.push("action")]]);
  log.length = 0;
  return appended[0];
};
const out = {};
menu = open(); menu.kids[0].props.onclick();
out.choice = [...log];
menu = open(); menu.handlers.keydown({ key: "Escape" });
out.escape = [...log];
menu = open(); outside({ target: {} });
out.outside = [...log];
console.log(JSON.stringify(out));
"""

    def test_focus_returns_to_the_opener(self):
        result = node(self.SCRIPT % {"source": jsfunction.source_of("bookmarks.js", "contextMenuAt")})
        self.assertEqual(result, {"choice": ["focus opener", "action"], "escape": ["focus opener"], "outside": []})


@unittest.skipUnless(shutil.which("node"), "Node absent")
class Markdown(unittest.TestCase):
    PRELUDE = ('globalThis.window = globalThis; globalThis.document = {addEventListener() {}, querySelectorAll: () => [],'
               ' getElementById: () => null, createElement: () => ({})}; globalThis.localStorage = {getItem: () => null, setItem() {}};\n')

    def render(self, source):
        code = self.PRELUDE + f'const {{ markdownToHtml }} = await import("{(ROOT / "static/js/markdown.js").as_uri()}");\n' \
            'const refs = (s) => s.replace(/\\[(\\d+)\\]/g, \'<a class="ai-ref" href="#r$1">[$1]</a>\');\n' \
            f"console.log(JSON.stringify(markdownToHtml({json.dumps(source)}, {{ refs }})));"
        done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def test_link_address_is_left_alone_by_emphasis_and_references(self):
        out = self.render("[t](http://x/`c`[12])")
        self.assertIn('<a href="http://x/%60c%60', out)
        self.assertNotIn("<code>", out)
        out = self.render("[t](http://x/_a_/b)")
        self.assertNotIn("<em>", out)
        self.assertIn('href="http://x/%5Fa%5F/b"', out)
        self.assertIn('<a href="http://x/a" target="_blank"', self.render("[t](http://x/a) et *fin*"))
        # sans « [texte] » devant : pas un lien, le texte (ici du code) reste tel quel
        self.assertIn("<code>foo](https://x.org/a_b*c)</code>", self.render("voir `foo](https://x.org/a_b*c)` ici"))

    def test_code_fence_indented_under_a_list_item(self):
        source = "1. Script :\n   ```python\n   for k in range(3):\n       print(k)\n\n   # fin\n   ```\n2. Suite"
        code = "<pre><code>for k in range(3):\n    print(k)\n\n# fin</code></pre>"
        self.assertEqual(self.render(source), f'<ol><li>Script :</li></ol>{code}<ol start="2"><li>Suite</li></ol>')
        # des accents graves fermés sur la même ligne ne commencent pas un bloc
        self.assertNotIn("<pre>", self.render("- a\n  ```x``` puis\n- b"))
        split = jsfunction.source_of("ai.js", "splitBlocks")
        blocks = node(f"{split}\nconsole.log(JSON.stringify(splitBlocks({json.dumps(source)}).length));")
        self.assertEqual(blocks, 1)  # la ligne vide du code ne coupe pas le bloc
        # une ligne du code qui ouvre et ferme ``` ne le termine pas (même règle des deux côtés)
        nested = "```\n```x```\n\ny\n```"
        self.assertEqual(self.render(nested), "<pre><code>```x```\n\ny</code></pre>")
        self.assertEqual(node(f"{split}\nconsole.log(JSON.stringify(splitBlocks({json.dumps(nested)}).length));"), 1)


def node_stdin(code):
    """Comme node(), le code sur l'entrée : un module entier dépasse la ligne de commande de Windows."""
    done = subprocess.run(["node", "--input-type=module"], input=code, capture_output=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def module_source(path):
    """static/js/<path> sans ses `import` ni ses `export` : le test fournit les noms importés."""
    text = (ROOT / "static/js" / path).read_text(encoding="utf-8")
    return re.sub(r"^export ", "", re.sub(r"^import .*\n", "", text, flags=re.M), flags=re.M)


@unittest.skipUnless(shutil.which("node"), "Node absent")
class RecommendedCategories(unittest.TestCase):
    """Une catégorie choisie sur l'onglet arXiv ne filtre pas l'onglet Recommandés (aucune pastille pour l'y retirer)."""

    SCRIPT = """
const element = (tag) => ({ tag, children: [], classList: { add() {}, remove() {}, contains: () => false }, addEventListener() {},
  replaceChildren(...kids) { this.children = kids; }, append() {}, querySelector: () => null, querySelectorAll: () => [] });
const h = (tag, attrs, ...kids) => Object.assign(element(tag), { children: kids.flat() });
const t = (key) => key, tn = (key) => key, settings = {}, icons = {};
const api = { feed: async () => ({ categories: [], refreshed: {}, items: [
  { key: "a", title: "A", authors: [], abstract: "", categories: ["math.CV"], relevance: 1 },
  { key: "b", title: "B", authors: [], abstract: "", categories: [], relevance: 0.5 } ] }) };
const hoursSince = () => 0, timeAgo = () => "", typesetTex = async () => {}, useSelectionBar = () => () => {};
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.addEventListener = () => {};
%s
feedTools = () => ({ toolbar: element("div"), active: element("div"), update() {}, close() {} });
feedCard = (item) => item.key;
memory.categories.add("math.CV");
const body = element("div");
await renderList(body, "recommended");
const list = body.children.at(-1);
console.log(JSON.stringify(list.children.flatMap((section) => section.children)));
process.exit(0);
"""

    def test_recommendations_are_not_filtered_by_category(self):
        self.assertEqual(node_stdin(self.SCRIPT % module_source("feed.js")), ["a", "b"])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class LoadDuringRequest(unittest.TestCase):
    """load() de ai.js rendu après le départ d'une demande : elle garde son objet, sa réponse s'affiche."""

    SCRIPT = """
const currentModel = () => "m", modelOf = (p) => p, requestAnimationFrame = () => 1;
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
let serve, send;
const api = { aiExchanges: () => new Promise((resolve) => { serve = () => resolve(
  [{ id: 5, status: "done", answer: "avant" }, { id: 7, status: "running", answer: "" }]); }) };
const streamAI = (id, body, onEvent) => new Promise((resolve) => { send = (event) => { if (event) onEvent(event); else resolve(); }; });
class Assistant {
%s
  canAsk() { return true; }
  viewOf() { return "questions"; }
  byChapter() { return false; }
  place() { return "questions"; }
  inPdf() { return false; }
  readsImages() { return false; }
  onChange() {}
}
const out = [];
for (const listFirst of [false, true]) {  // la liste arrive après, puis avant le numéro de la demande
  const a = new Assistant();
  Object.assign(a, { paper: { id: "p" }, exchanges: [], running: null, pending: {}, docPending: {}, positions: {}, chapters: [] });
  const asked = a.ask({ task: "ask", question: "?" });
  const loaded = a.load();
  await tick();
  if (listFirst) { serve(); await loaded; }
  send({ exchange: { id: 7, status: "running" } });
  if (!listFirst) { serve(); await loaded; }
  send({ delta: "hello" });
  send({ done: true, exchange: { id: 7, status: "done", answer: "hello" } });
  send(null);
  await asked;
  out.push(a.exchanges.map((e) => [e.id, e.status, e.answer]));
}
console.log(JSON.stringify(out));
"""

    def test_answer_is_shown(self):
        methods = "\n".join(jsfunction.method_source("ai.js", name) for name in ("load", "reloadExchanges", "ask"))
        expected = [[5, "done", "avant"], [7, "done", "hello"]]
        self.assertEqual(node_stdin(self.SCRIPT % methods), [expected, expected])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class UpdateButton(unittest.TestCase):
    """updatePaper de library.js : un téléchargement qui échoue n'est pas annoncé « Article mis à jour »."""

    SCRIPT = """
const t = (key) => key, icons = {}, openRoute = () => {}, toasts = [], toast = (message) => toasts.push(message);
let failed, version;
const api = { refresh: async () => {}, importing: async () => ({ running: false, failed }),
  papers: async () => [{ id: "p", version }], versions: async () => ({ versions: [] }) };
%s
for ([failed, version] of [[true, 1], [false, 1], [false, 2]]) await updatePaper({ id: "p", version: 1 });
console.log(JSON.stringify(toasts));
"""

    def test_failed_download_is_said(self):
        self.assertEqual(node(self.SCRIPT % jsfunction.source_of("library.js", "updatePaper")),
                         ["feed.newVersionFailed", "library.updated", "library.updated"])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class RelatedWhileBuilding(unittest.TestCase):
    """Un autre article demandé par l'adresse pendant une construction : construit. Celui de la construction ou du
    graphe affiché : la construction en cours reprise."""

    SCRIPT = """
const element = () => ({ classList: { add() {}, remove() {} }, addEventListener() {}, replaceChildren() {}, append() {}, contains: () => false });
const h = element, t = (key) => key, icons = {}, navigation = {}, settings = {}, currentModel = () => "";
const asked = [], cancelled = [];
let finish;
const api = {
  related: async (query) => { asked.push(query);
    return query === "2101.00001" ? { state: "done", graph: { origin: { arxivId: query } } } : { id: query, state: "building" }; },
  relatedStatus: () => new Promise(() => {}), relatedCancel: async (id) => cancelled.push(id),
};
globalThis.addEventListener = () => {}; globalThis.removeEventListener = () => {};
globalThis.document = { createTextNode: element, activeElement: null };
globalThis.cancelAnimationFrame = () => {};
globalThis.setTimeout = () => 0;
globalThis.location = { hash: "" };
%s
const visit = async (route) => {  // la page ouverte puis quittée
  location.hash = route ? `#/related/${encodeURIComponent(route)}` : "#/related";
  (await renderRelated(element(), route))();
  for (let i = 0; i < 10; i++) await null;
};
await visit("2101.00001");                 // son graphe est là, la page quittée avant de le dessiner
"""

    def test_other_paper_is_built(self):
        script = self.SCRIPT % module_source("related.js")
        script += """
asked.length = 0;
await visit("math.DG/0601001");            // construction en cours
for (const route of ["math/0601001", "2101.00001", null]) await visit(route);
const kept = [...asked];
await visit("2102.00002");                 // un autre : construit, le premier annulé
state.pending.query = "https://arxiv.org/abs/2102.00002v3";  // saisi ainsi dans le champ
await visit("2102.00002");
const all = [...asked];
location.hash = "#/related/2103.00003";    // sur la page de cet article, un autre saisi dans le champ
state.pending = { query: "2104.00004", from: location.hash, promise: new Promise(() => {}) };
await visit("2103.00003");                 // retour sur la page : la construction en cours reprise
console.log(JSON.stringify([kept, all, cancelled, asked.length - all.length]));
"""
        self.assertEqual(node_stdin(script),
                         [["math.DG/0601001"], ["math.DG/0601001", "2102.00002"], ["math.DG/0601001"], 0])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class LongThread(unittest.TestCase):
    """Redessin d'un long fil (ai.js) : peu de tables de tous les échanges, même quand chaque question en suit une autre."""

    def test_editable_of_a_long_reply_thread(self):
        methods = "\n".join(jsfunction.method_source("ai.js", name)
                            for name in ("editable", "viewOf", "rootOf", "chapterOfExchange", "byChapter", "place"))
        script = "\n".join([
            "class Assistant {", methods, "}",
            "let tables = 0;",
            "class Counted extends Array { map(fn) { tables++; return Array.from(this).map(fn); } }",
            "const a = Object.assign(new Assistant(), { chapters: [], isArticle: false });",
            "a.exchanges = Counted.from([{ id: 1, task: 'ask' }, ...Array.from({ length: 39 }, (_, i) => ({ id: i + 2, task: 'ask', parent_id: 1 })),",
            "  { id: 41, task: 'review' }, { id: 42, task: 'ask', parent_id: 41 }, { id: 43, task: 'summary' }]);",
            "const last = Array.from(a.exchanges).filter((e) => a.editable(e)).map((e) => e.id);",
            "console.log(JSON.stringify([last, tables < 10 * a.exchanges.length]));"])
        self.assertEqual(node(script), [[40, 42], True])

    def test_no_table_for_root_questions(self):
        script = "\n".join([
            "class Assistant {", jsfunction.method_source("ai.js", "rootOf"), "}",
            "let tables = 0;",
            "class Counted extends Array { map(fn) { tables++; return Array.from(this).map(fn); } }",
            "const a = new Assistant();",
            "a.exchanges = Counted.from([{ id: 1, task: 'summary' }, { id: 2, parent_id: 1 }, { id: 3, parent_id: 2 }]);",
            "const root = a.rootOf(a.exchanges[0]).id, free = tables, followUp = a.rootOf(a.exchanges[2]).id;",
            "console.log(JSON.stringify([root, free, followUp]));"])
        self.assertEqual(node(script), [1, 0, 1])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class DiagramRows(unittest.TestCase):
    """Diagrammes (matrices TikZ) : hauteur dont LaTeXML les pose trop haut (valeurs de 2510.13564 et 2510.13579)."""

    def raised(self, matrix, rows, d=-1):
        return jsfunction.run("figures.js", "matrixRaise", """(() => {
          const element = (d, f) => ({ transform: { baseVal: { consolidate: () => ({ matrix: { a: 1, b: 0, c: 0, d, e: 0, f } }) } } });
          const rows = %s.map((f) => element(1, f));
          return Math.round(matrixRaise(Object.assign(element(%s, %s), { querySelectorAll: () => rows })) * 100) / 100;
        })()""" % (json.dumps(rows), d, matrix))

    def test_raise_is_the_gap_to_the_last_row(self):
        self.assertEqual(self.raised(75.57, [16.81, 67.05]), 8.52)  # ancienne version de LaTeXML
        self.assertEqual(self.raised(67.05, [16.81, 67.05]), 0)  # récente : déjà sur sa ligne de base
        self.assertEqual(self.raised(75.57, []), 0)
        self.assertEqual(self.raised(75.57, [16.81], d=1), 0)  # autre repère : rien
        self.assertEqual(jsfunction.run("figures.js", "matrixRaise", "matrixRaise(undefined)"), 0)


if __name__ == "__main__":
    unittest.main()
