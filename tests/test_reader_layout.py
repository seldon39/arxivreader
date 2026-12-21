"""Mise en page du lecteur : bandeau du texte caché collé sous la barre, tableaux et boîtes de LaTeXML (latexml.css).

Le rendu lui-même se vérifie dans WebKit et Chrome (MAINTENANCE, section 9) ; ces tests gardent les règles qui le font."""

import json
import pathlib
import re
import shutil
import subprocess
import unittest

from tests import jsfunction

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP_CSS = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
LATEXML_CSS = (ROOT / "static/css/latexml.css").read_text(encoding="utf-8")


def declarations(css, selector):
    """Déclarations (propriété → valeur) des règles dont la liste de sélecteurs contient exactement `selector`."""
    found = {}
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        if selector in [s.strip() for s in re.split(r",(?![^()]*\))", selectors)]:  # virgules hors de :has(…), :where(…)
            for item in body.split(";"):
                if ":" in item:
                    name, value = item.split(":", 1)
                    found[name.strip()] = value.strip()
    return found


@unittest.skipUnless(shutil.which("node"), "Node absent")
class HiddenTextNext(unittest.TestCase):
    """« Suivant » : le passage s'arrête sous le bandeau resté en haut, pas derrière lui."""

    def scroll(self, call):
        code = """
let target = null;
const scrollTo = (options) => { target = options.top; };
const scrollY = 1000, innerHeight = 800;
class Reader {
%s
  viewTop() { return 100; }
}
const element = { getBoundingClientRect: () => ({ top: 600 }) };
new Reader().%s;
console.log(JSON.stringify(target));
""" % (jsfunction.method_source("reader.js", "scrollToElement"), call)
        return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)

    def test_margin_keeps_the_passage_below_the_banner(self):
        self.assertEqual(self.scroll("scrollToElement(element)"), 1000 + 600 - 100 - 12)
        self.assertEqual(self.scroll("scrollToElement(element, true, 60)"), 1000 + 600 - 100 - 12 - 60)

    def test_banner_passes_its_height(self):
        reader = (ROOT / "static/js/reader.js").read_text(encoding="utf-8")
        self.assertIn("margin: notice.offsetHeight", reader)


class HiddenTextBanner(unittest.TestCase):
    def test_banner_sticks_under_the_toolbar_while_shown(self):
        rule = declarations(APP_CSS, ".paper.reveal-hidden > .hidden-notice")
        self.assertEqual(rule.get("position"), "sticky")
        self.assertIn("--toolbar-h", rule.get("top", ""))


class ArticleUnderInterface(unittest.TestCase):
    """Un article (classes de l'application, position absolue et z-index d'une page fabriquée) ne couvre pas l'interface."""

    def test_article_has_its_own_stacking_context_below_the_panes(self):
        article = declarations(APP_CSS, ".paper-content:not(.tex-statements)")
        self.assertEqual((article.get("position"), article.get("isolation")), ("relative", "isolate"))
        # le sommaire précède l'article dans la page : sans z-index, celui-ci passerait dessus
        self.assertEqual(declarations(APP_CSS, ".toc").get("z-index"), "1")

    def test_statements_of_a_pdf_paper_stay_out_of_the_page(self):
        # énoncés de la source TeX (class="paper-content tex-statements") : hors du flux, sinon la page s'allonge
        self.assertEqual(declarations(APP_CSS, ".tex-statements").get("position"), "fixed")
        for css in (APP_CSS, LATEXML_CSS):
            self.assertNotIn("position", declarations(css, ".paper-content"))


class LatexmlBoxes(unittest.TestCase):
    def test_span_tabular_is_a_table(self):
        """Tableau fait de <span> (bloc d'auteurs, \\resizebox) : sinon son texte coule et se coupe lettre par lettre."""
        for selector, display in (("span.ltx_tabular", "inline-table"), ("span.ltx_tr", "table-row"),
                                  ("span.ltx_td", "table-cell"), ("span.ltx_tbody", "table-row-group")):
            self.assertEqual(declarations(LATEXML_CSS, selector).get("display"), display, selector)

    def test_transformed_box_takes_its_natural_size(self):
        """\\resizebox : la boîte extérieure garde la taille transformée, que la transformation n'atteint pas."""
        rule = declarations(LATEXML_CSS, ".ltx_transformed_outer")
        self.assertEqual(rule.get("width"), "auto !important")
        self.assertEqual(rule.get("height"), "auto !important")

    def test_sidewaystable_is_read_upright(self):
        rule = declarations(LATEXML_CSS, ".ltx_table.ltx_transformed_outer > .ltx_transformed_inner")
        self.assertEqual(rule.get("transform"), "none !important")

    def test_zero_width_author_boxes_take_their_size(self):
        self.assertEqual(declarations(LATEXML_CSS, '.ltx_inline-block[style*="width:0.0pt"]').get("width"), "auto !important")
        self.assertEqual(declarations(LATEXML_CSS, "span.ltx_td").get("white-space"), "nowrap")
        self.assertEqual(declarations(LATEXML_CSS, '.ltx_tabular[style*="width"] .ltx_td').get("white-space"), "normal")

    def test_no_automatic_hyphenation_in_cells(self):
        self.assertEqual(declarations(LATEXML_CSS, ".ltx_td").get("hyphens"), "manual")


class SpanBlocks(unittest.TestCase):
    """Énoncé encadré (\\fbox, framed : théorèmes 3.1, 3.4, 4.1 de 2506.03074v1) : LaTeXML l'écrit tout en <span>."""

    def test_frame_is_a_box_not_a_border_on_each_line(self):
        rule = declarations(LATEXML_CSS, "span.ltx_framed:has(.ltx_theorem, .ltx_proof, .ltx_para, .ltx_eqn_table)")
        self.assertEqual(rule.get("display"), "block")
        self.assertNotIn("display", declarations(LATEXML_CSS, "span.ltx_framed"))  # \fbox{mot} : reste en ligne

    def test_statement_and_paragraphs_inside_are_blocks(self):
        """Spécificité nulle : le titre d'énoncé en tête de ligne (.ltx_runin + .ltx_para) reste en ligne."""
        rule = declarations(LATEXML_CSS, ":where(.ltx_inline-logical-block, span.ltx_framed) "
                                         ":where(span.ltx_theorem, span.ltx_proof, span.ltx_para, span.ltx_p)")
        self.assertEqual(rule.get("display"), "block")
        self.assertEqual(declarations(LATEXML_CSS, ".ltx_runin + .ltx_para").get("display"), "inline")

    def test_span_equation_is_a_table(self):
        for selector, display in (("span.ltx_eqn_table", "table"), ("span.ltx_eqn_table > span:not([class])", "table-row-group"),
                                  ("span.ltx_eqn_row", "table-row"), ("span.ltx_eqn_cell", "table-cell")):
            self.assertEqual(declarations(LATEXML_CSS, selector).get("display"), display, selector)



@unittest.skipUnless(shutil.which("node"), "Node absent")
class AlgorithmNumbers(unittest.TestCase):
    """algorithm2e : LaTeXML écrit le numéro d'une ligne au début de la suivante. Données réelles (numéros du HTML
    d'arXiv, ligne par ligne ; « c » commentaire /* */, « e » ligne vide) et numéros attendus, lus dans le PDF."""

    def numbers(self, html):
        lines = [{"tags": [] if tag in "-ce" else [int(n) for n in tag.split("+")], "numbered": tag not in "ce"}
                 for tag in html.split()]
        return jsfunction.run("amsfix.js", "algorithmLineNumbers", f"algorithmLineNumbers({json.dumps(lines)})")

    def test_shifted_by_one_line(self):
        # 2506.03074v1, algorithme 2 (ECaD) : PDF 1 Compute … 6 Return
        self.assertEqual(self.numbers("- 1 2 3 4 5 e"), [1, 2, 3, 4, 5, 6, None])
        # algorithme 1 : Input (1), commentaire, for (2) … ; Return (10)
        self.assertEqual(self.numbers("- c 1 2 3 c 4 5 6 7 8 9 e"),
                         [1, None, 2, 3, 4, None, 5, 6, 7, 8, 9, 10, None])

    def test_two_numbers_on_one_line(self):
        # 2506.03074v5, algorithme 1 : « 7 8 » sur la ligne Compute ; PDF : Compute 8, puis 9, 10, 11 (Return)
        self.assertEqual(self.numbers("- c 1 2 3 4 c 5 6 7+8 9 10 11 e"),
                         [1, None, 2, 3, 4, 5, None, 6, 7, 8, 9, 10, 11, None])

    def test_left_alone_when_right_or_unclear(self):
        self.assertIsNone(self.numbers("1 2 3 e"))           # déjà juste
        self.assertIsNone(self.numbers("- - - 1 2 e"))       # trois lignes sans numéro pour deux : on ne devine pas
        self.assertIsNone(self.numbers("- 1 3 e"))           # numéros qui sautent
        self.assertIsNone(self.numbers("- - e"))             # aucun numéro

    def test_frames_of_a_ruled_algorithm(self):
        self.assertEqual(declarations(LATEXML_CSS, ".ltx_framed_top").get("border-width"), "1px 0 0")
        self.assertEqual(declarations(LATEXML_CSS, ".ltx_framed_topbottom").get("border-width"), "1px 0")

@unittest.skipUnless(shutil.which("node"), "Node absent")
class FigureRepairReload(unittest.TestCase):
    """Image absente : l'article est rechargé une fois après la réparation, pas sans fin quand l'image manque toujours."""

    def reloads(self):
        code = """
let reloads = 0, timers = [];
const setTimeout = (run) => timers.push(run);
const dispatchEvent = () => { reloads += 1; };
class HashChangeEvent {}
const api = { figures: async () => ({ missing: 0, repairing: false }) };
%s
function page() {  // une ouverture de l'article, dont une image échoue
  let fail;
  const reader = { paper: { id: "tex-1" }, content: { isConnected: true, addEventListener: (type, run) => { fail = run; } } };
  (function () {
%s
  }).call(reader);
  fail({ target: { tagName: "IMG", getAttribute: () => "/api/papers/tex-1/html/assets/x.png" } });
}
(async () => {
  for (let load = 0; load < 4; load++) {
    page();
    while (timers.length) await timers.shift()();
  }
  console.log(JSON.stringify(reloads));
})();
""" % (jsfunction.lines_of("reader.js", "const figureReloads", "const figureReloads")
       if "const figureReloads" in (ROOT / "static/js/reader.js").read_text(encoding="utf-8") else "",
       jsfunction.lines_of("reader.js", "      let watching = false;", "      }, true);"))
        return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)

    def test_one_reload_per_paper(self):
        self.assertEqual(self.reloads(), 1)

    def test_missing_figure_keeps_its_row(self):
        """Sous-figures côte à côte : une image non produite compte comme une image, la rangée reste groupée."""
        packed = node("""
let packed;
const cell = (holds) => ({ classList: { contains: () => true }, querySelector: (selector) => selector.split(", ").includes(holds) });
const flex = { children: [cell("img"), cell(".arx-figure-missing")], classList: { toggle: (_, on) => { packed = on; } } };
(function () {
%s
}).call({ content: { querySelectorAll: () => [flex] } });
console.log(JSON.stringify(packed));
""" % jsfunction.lines_of("reader.js", '    for (const flex of this.content.querySelectorAll(".ltx_flex_figure")) {', "    }"))
        self.assertTrue(packed)


def node(code):
    done = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True, encoding="utf-8")
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "Node absent")
class CollapsedProofFigures(unittest.TestCase):
    """Diagramme d'une preuve repliée : pas mis en page à la taille 0, et mis en page au dépliage."""

    def run_reader(self, call):
        return node("""
let calls = [];
const t = (key) => key;
const layoutFigures = (cards) => calls.push(["figures", cards]);
class Reader {
%s
%s
%s
  markWideMath(root) { calls.push(["math", root.name]); }
  updateFoldButton() {}
  relayout(change) { change(); }
}
const toggle = { setAttribute() {}, querySelector: () => ({}) };
const proof = (name, inside) => ({ name, contains: (card) => inside.includes(card), querySelector: () => toggle,
  classList: { on: true, toggle(_, value) { this.on = value; }, contains() { return this.on; } } });
const reader = new Reader();
reader.figures = ["a", "b"];
const first = proof("p1", ["a"]);
reader.content = { name: "content", contains: () => true, querySelectorAll: () => [first, proof("p2", ["b"])] };
%s;
console.log(JSON.stringify(calls));
""" % (jsfunction.method_source("reader.js", "setProof"), jsfunction.method_source("reader.js", "layoutUnfolded"),
       jsfunction.method_source("reader.js", "foldAll"), call))

    def test_unfolding_lays_out_the_proof_only(self):
        self.assertEqual(self.run_reader("reader.setProof(first, false)"), [["figures", ["a"]], ["math", "p1"]])
        self.assertEqual(self.run_reader("reader.setProof(first, true)"), [])
        self.assertEqual(self.run_reader("reader.setProof(first, false, { update: false })"), [])

    def test_unfold_all_lays_out_once(self):
        self.assertEqual(self.run_reader("reader.foldAll()"), [["figures", ["a", "b"]], ["math", "content"]])

    def test_copies_are_laid_out_again_when_their_width_changes(self):
        """Fiche des dépendances : volet redimensionné, ou ouvert après coup."""
        widths = node("""
let resize, laid = [];
class ResizeObserver { constructor(run) { resize = run; } observe() {} }
const root = { clientWidth: 0, querySelectorAll: () => ["card"] };
const layoutFigures = () => laid.push(root.clientWidth);
%s
followCopies(root);
for (const width of [0, 300, 300, 260]) { root.clientWidth = width; resize(); }
console.log(JSON.stringify(laid));
""" % jsfunction.source_of("figures.js", "followCopies"))
        self.assertEqual(widths, [300, 260])

    def test_copy_keeps_what_lays_out_its_labels(self):
        """Aperçu et fiche des dépendances : cloneNode ne recopie pas les propriétés des étiquettes."""
        copied = node("""
%s
class Reader {
%s
}
const nothing = { querySelectorAll: () => [], classList: { remove() {} }, removeAttribute() {} };
const label = (props) => ({ ...props, querySelector: () => "mark" });
const card = (labels) => ({ matches: () => false, querySelectorAll: () => labels });
const copy = label({});
const statement = (copied) => ({ ...nothing, matches: () => false,
  querySelectorAll: (selector) => (selector === ".figure-card" ? [copied] : []) });
const element = { ...statement(card([label({ basePx: 13, geometry: "g", paragraph: true })])),
  cloneNode: () => statement(card([copy])) };
new Reader().clean(element);
console.log(JSON.stringify(copy));
""" % (jsfunction.source_of("figures.js", "copyCard"), jsfunction.method_source("reader.js", "clean")))
        self.assertEqual((copied["basePx"], copied["geometry"], copied["paragraph"], copied["baselineMark"]), (13, "g", True, "mark"))
        reader = (ROOT / "static/js/reader.js").read_text(encoding="utf-8")
        self.assertIn('layoutFigures(box.querySelectorAll(".figure-card"))', reader)  # aperçu
        self.assertIn("followCopies(card)", reader)  # fiche


@unittest.skipUnless(shutil.which("node"), "Node absent")
class ParagraphLabels(unittest.TestCase):
    """Paragraphe d'un dessin (\\parbox, nœud « text width ») : centré seulement dans la forme de son nœud."""

    def layout(self, shape, box, height=None, scale=1, centring=False):
        """(gauche, haut, largeur permise) de l'étiquette posée dans la boîte (x, y, l, h) d'une forme (l, h) ; dessin
        centré (`centring`) : (lignes centrées,)."""
        x, y, w, h = box
        return node("""
const PADDING = 14;
class DOMPoint { constructor(x, y) { this.x = x; this.y = y; } }
const viewBoxScale = () => %s;
const shapesOf = () => [{ left: 0, top: 0, right: %s, bottom: %s }];
%s
const inner = { style: {} };
const label = { geometry: { x: %s, y: %s, w: %s, h: %s }, matrix: { a: 1, b: 0, transformPoint: (p) => p }, basePx: 16,
  paragraph: true, style: {}, offsetWidth: %s, offsetHeight: %s, querySelectorAll: () => [inner], querySelector: () => null,
  classList: { toggle(_, on) { this.centred = on; } } };
const svg = { viewBox: { baseVal: { x: 0, y: 0, width: 800, height: 400 } }, classList: { contains: () => %s },
  getBoundingClientRect: () => ({ width: 800, height: 400 }) };
layoutFigure({ querySelector: () => svg, querySelectorAll: () => [label], style: { setProperty() {} } });
console.log(JSON.stringify(%s));
""" % (scale, shape[0], shape[1], jsfunction.source_of("figures.js", "layoutFigure"), x, y, w, h, w, height or h,
       json.dumps(centring), "[label.classList.centred]" if centring
       else "[label.style.left || null, label.style.top || null, inner.style.maxWidth || null]"))

    def test_legend_in_the_right_half_of_a_large_frame_stays_there(self):
        # avant : large de 40 px, au milieu du cadre
        self.assertEqual(self.layout((780, 260), (468, 20, 200, 40)), ["468px", "20px", "200px"])
        # débordant du cadre à droite : toujours lisible
        self.assertEqual(self.layout((780, 260), (600, 20, 200, 40)), ["600px", "20px", "160px"])

    def test_caption_at_the_top_of_a_square_frame_stays_at_the_top(self):
        self.assertEqual(self.layout((400, 400), (90, 10, 220, 40))[:2], ["90px", "10px"])
        # cadre large et bas : la marge de côté ne compte pas en hauteur
        self.assertEqual(self.layout((308, 113), (55, 5, 197, 22))[:2], ["55px", "5px"])
        # ses lignes restent centrées dans un dessin centré ; pas celles d'une légende dans un coin
        self.assertEqual(self.layout((308, 113), (55, 5, 197, 22), centring=True), [True])
        self.assertEqual(self.layout((400, 400), (110, 10, 180, 40), centring=True), [True])
        self.assertEqual(self.layout((780, 260), (468, 20, 200, 40), centring=True), [False])

    def test_alone_in_its_node_is_centred(self):
        # 2611.12107 fig. 9 : texte plus haut que LaTeXML ne le compte, centré dans son nœud
        self.assertEqual(self.layout((200, 60), (8, 8, 184, 40), height=56), ["8px", "2px", "184px"])
        # nœud haut (« minimum height »), texte posé par TeX à mi-hauteur
        self.assertEqual(self.layout((120, 200), (10, 90, 100, 20), height=40)[1], "80px")
        # texte compté plus large que le nœud : même marge à droite qu'à gauche
        self.assertEqual(self.layout((200, 80), (6, 8, 220, 40))[2], "188px")

    def test_hidden_drawing_is_left_alone(self):
        self.assertEqual(self.layout((200, 60), (8, 8, 184, 40), scale=0), [None, None, None])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class AmsBibliography(unittest.TestCase):
    """Référence d'un .bib remise au format amsplain : les champs des blocs d'origine, qui sont retirés, y sont tous.
    Champs tels que LaTeXML 0.8.8 les écrit."""

    def entry(self, kind, **fields):
        return node("""
%s
const h = (tag, attrs, ...children) => ({ children, append(...more) { this.children.push(...more); } });
const text = (value) => [value].flat(Infinity).map((v) => (typeof v === "string" ? v : text(v.children))).join("");
const fields = %s;
let entry;
const item = { classList: { contains: (name) => name === "ltx_bib_%s" }, append: (made) => { entry = made; }, querySelectorAll: () => [],
  querySelector: (selector) => {
    const value = fields[selector.replace(".ltx_bib_", "")];
    return value === undefined ? null : { textContent: value, cloneNode: () => ({ childNodes: [value] }) };
  } };
amsBibliography({ querySelectorAll: () => [item] });
console.log(JSON.stringify(text(entry.children)));
""" % (jsfunction.source_of("amsfix.js", "amsBibliography"), json.dumps(fields), kind))

    def test_volume_of_a_book_without_series(self):
        self.assertEqual(self.entry("book", author="S. Kobayashi", title="Foundations", year=" (1969)", volume="II", publisher="Interscience"),
                         "S. Kobayashi, Foundations, vol. II, Interscience, 1969.")
        self.assertEqual(self.entry("book", author="R. Wells", title="Analysis", edition="Third edition", series="GTM", volume="65",
                                    publisher="Springer"), "R. Wells, Analysis, GTM, vol. 65, Third edition, Springer.")

    def test_website_has_no_type(self):
        # « (Website) » : ajouté par LaTeXML à une entrée @online, absent du .bib
        self.assertEqual(self.entry("website", author="A. Web", title="Notes", type="(Website)", year=" (2020)"), "A. Web, Notes, 2020.")

    def test_thesis_type_and_report_number(self):
        self.assertEqual(self.entry("thesis", author="J. Doe", title="On kernels", type="Ph.D. Thesis", publisher="ENS", year=" (2001)"),
                         "J. Doe, On kernels, Ph.D. Thesis, ENS, 2001.")
        self.assertEqual(self.entry("report", author="J. Roe", title="Report", type="Technical report", number="42", publisher="MIT",
                                    year=" (2002)"), "J. Roe, Report, Technical report 42, MIT, 2002.")


@unittest.skipUnless(shutil.which("node"), "Node absent")
class PunctuationGroups(unittest.TestCase):
    """Parenthèse et ponctuation collées à leur formule, mais jamais à l'intérieur d'une autre formule."""

    def test_math_inside_mtext_is_not_wrapped(self):
        block = jsfunction.lines_of("reader.js", '    this.content.querySelectorAll("math:not(.math-group math)', "    });")
        wrapped = node("""
const Node = { TEXT_NODE: 3 };
let wrapped = [];
const h = () => ({ append() {}, prepend() {} });
const math = (name, parent) => ({ textContent: name, parentElement: { closest: () => parent }, getAttribute: () => null,
  previousSibling: { nodeType: 3, data: "(", length: 1 }, nextSibling: null, replaceWith() { wrapped.push(name); } });
(function () {
%s
}).call({ content: { querySelectorAll: () => [math("outer", null), math("inner", "outer")] } });
console.log(JSON.stringify(wrapped));
""" % block)
        self.assertEqual(wrapped, ["outer"])


@unittest.skipUnless(shutil.which("node"), "Node absent")
class GraphDeselect(unittest.TestCase):
    """Graphe des dépendances : un clic à côté des énoncés revient au graphe sans énoncé choisi."""

    def deselects(self, on_node, selected):
        target = "{ closest: (s) => (%s && s === '.node' ? {} : null) }" % ("true" if on_node else "false")
        return jsfunction.run("graph.js", "deselects", f"deselects({target}, {json.dumps(selected)})")

    def test_click_beside_a_statement_clears_the_choice(self):
        self.assertTrue(self.deselects(False, "thm1"))

    def test_click_on_a_statement_or_with_nothing_chosen_does_not(self):
        self.assertFalse(self.deselects(True, "thm1"))
        self.assertFalse(self.deselects(False, None))

    def test_wired_in_the_graph_and_the_panel(self):
        graph = (ROOT / "static/js/graph.js").read_text(encoding="utf-8")
        reader = (ROOT / "static/js/reader.js").read_text(encoding="utf-8")
        self.assertIn("if (deselects(event.target, selected)) onSelect(null);", graph)
        self.assertIn("onSelect: (id) => (id ? this.select(id, { scroll: true }) : this.select(null)),", reader)

class GraphFullScreenIcon(unittest.TestCase):
    """Graphe des dépendances : le plein écran est une icône (flèches vers les coins) à droite de la barre d'outils."""

    def test_icon_with_its_name(self):
        reader = (ROOT / "static/js/reader.js").read_text(encoding="utf-8")
        util = (ROOT / "static/js/util.js").read_text(encoding="utf-8")
        self.assertIn('h("button", { class: "icon-button", type: "button", title: t("graph.expand"), "aria-label": t("graph.expand"),', reader)
        self.assertIn("html: icons.maximize, onclick: () => this.openGraphOverlay() });", reader)
        self.assertIn('h("div", { class: "graph-actions" }, expand)', reader)
        self.assertIn("  maximize: '<svg", util)

if __name__ == "__main__":
    unittest.main()
