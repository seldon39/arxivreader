"""Nettoyage du HTML d'arXiv : on ne garde que le contenu de l'article et des balises sûres.

Le navigateur bloque de toute façon l'exécution de scripts (en-tête Content-Security-Policy,
voir main.py) ; ce filtre est une seconde barrière et retire la décoration de la page arXiv.
"""

import hashlib
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from bs4.element import PreformattedString


def arxiv_host(url):
    """Adresse d'arXiv (arxiv.org et ses sous-domaines : ar5iv.labs.arxiv.org…) ? Les images d'un article ne sont
    téléchargées que de là : une adresse absolue ailleurs (réseau local, autre site) n'est jamais demandée."""
    parts = urlparse(url)
    host = (parts.hostname or "").lower().rstrip(".")
    return parts.scheme in ("http", "https") and (host == "arxiv.org" or host.endswith(".arxiv.org"))

HTML_TAGS = {
    "a", "abbr", "article", "b", "blockquote", "br", "caption", "cite", "code", "col", "colgroup",
    "dd", "del", "div", "dl", "dt", "em", "figcaption", "figure", "footer", "h1", "h2", "h3", "h4",
    "h5", "h6", "header", "hr", "i", "img", "ins", "li", "mark", "ol", "p", "pre", "q", "s",
    "section", "small", "span", "strong", "sub", "sup", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "tt", "u", "ul", "var",
}
MATHML_TAGS = {
    "math", "semantics", "mrow", "mi", "mo", "mn", "ms", "mtext", "mspace", "msub", "msup",
    "msubsup", "mfrac", "msqrt", "mroot", "mover", "munder", "munderover", "mtable", "mtr",
    "mlabeledtr", "mtd", "mstyle", "mpadded", "mphantom", "menclose", "merror", "mmultiscripts",
    "mprescripts", "none", "maction",
}
SVG_TAGS = {
    "svg", "g", "path", "line", "rect", "circle", "ellipse", "polygon", "polyline", "text",
    "tspan", "foreignobject", "defs", "marker", "clippath", "lineargradient", "radialgradient",
    "stop", "pattern",
}
ALLOWED_TAGS = HTML_TAGS | MATHML_TAGS | SVG_TAGS

# Balises supprimées avec tout leur contenu (les autres balises inconnues sont « déballées »).
DROP_TAGS = {
    "script", "style", "iframe", "frame", "object", "embed", "form", "input", "button",
    "textarea", "select", "link", "meta", "noscript", "template", "audio", "video", "canvas",
    "base", "annotation", "annotation-xml", "nav", "use", "image", "animate", "set",
}

ALLOWED_ATTRS = {
    "id", "class", "title", "href", "src", "alt", "colspan", "rowspan", "style", "width",
    "height", "align", "valign", "lang", "dir",
    # MathML
    "display", "mathvariant", "stretchy", "fence", "separator", "lspace", "rspace", "largeop",
    "movablelimits", "accent", "accentunder", "columnalign", "rowalign", "rowspacing",
    "columnspacing", "columnlines", "rowlines", "frame", "linethickness", "displaystyle",
    "scriptlevel", "depth", "voffset", "minsize", "maxsize", "symmetric", "form", "alttext",
    "notation", "mathsize", "mathcolor", "mathbackground", "columnspan", "framespacing",
    # SVG
    "viewbox", "d", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry", "points",
    "transform", "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap",
    "stroke-linejoin", "fill-opacity", "stroke-opacity", "opacity", "font-size", "font-family",
    "font-weight", "font-style", "text-anchor", "dominant-baseline", "overflow", "version",
    "xmlns", "preserveaspectratio", "marker-end", "marker-start", "offset", "stop-color", "patternunits",
    "patterncontentunits", "patterntransform",
    # découpe, règle pair-impair, pointillés et dégradés des dessins TikZ
    "clip-path", "clip-rule", "fill-rule", "stroke-dashoffset", "stroke-miterlimit", "fx", "fy", "gradientunits",
    "gradienttransform", "spreadmethod", "stop-opacity",
}

UNSAFE_STYLE = re.compile(r"url\s*\(|expression|javascript|@import|behavior", re.I)
# renvoi à un élément de la page (découpe, dégradé ou motif d'un dessin) : le seul « url( » gardé
LOCAL_URL = re.compile(r"url\(\s*#[\w.:-]+\s*\)", re.I)
# position fixe ou collante : un élément de l'article pourrait couvrir l'interface (et ses liens s'ouvrir dehors) ;
# position relative ou absolue (texte remonté, \raisebox de LaTeXML) : gardée, elle reste dans l'article
PINNED = re.compile(r"position\s*:\s*(fixed|sticky)\s*(!important)?\s*;?", re.I)
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \t\r\n\f])?|(.))", re.S)  # « \r\n » : un seul blanc
DATA_IMAGE = re.compile(r"^data:image/(png|jpeg|gif|webp|svg\+xml)[;,]", re.I)

# Ce qui appartient à l'interface : un article n'a pas à porter ces identifiants (getElementById trouverait l'article
# avant la boîte de réglages ou le message), ces classes (gérées par les clics du lecteur) ni des liens « #/… » (routes)
RESERVED_IDS = {"view", "toast", "settings-dialog", "settings-button"}
RESERVED_ID_PREFIX = "setting-"
RESERVED_CLASSES = {"cross-open", "cross-badge", "ai-ref", "resize-shield"}  # resize-shield : voile plein écran

# Éléments de la page LaTeXML qui ne font pas partie de l'article.
NOISE_SELECTORS = [
    ".ltx_page_logo", ".ltx_page_navbar", ".ltx_page_footer", ".ltx_TOC", ".ltx_role_footer",
    ".package-alerts", ".ltx_ERROR",
]


def _normal_css(value):
    """Style tel que le navigateur le lit : échappements résolus (« fi\\78 ed » = « fixed », « u\\72l( » = « url( »).
    Les filtres PINNED et UNSAFE_STYLE ne s'appliquent qu'à cette forme."""
    return CSS_ESCAPE.sub(lambda m: _code_point(int(m.group(1), 16)) if m.group(1) else m.group(2), value)


def _code_point(number):
    """Caractère d'un échappement CSS : U+FFFD pour 0, une demi-paire (D800–DFFF) ou au-delà d'Unicode (CSS Syntax)."""
    return chr(0xFFFD if number == 0 or 0xD800 <= number <= 0xDFFF or number > 0x10FFFF else number)


def _unsafe(style):
    return UNSAFE_STYLE.search(LOCAL_URL.sub("", style))


def _clean_style(value):
    """Style nettoyé, ou None s'il est à retirer entièrement."""
    # « /* » : dans une chaîne ou après « \\ », le navigateur n'y voit pas un commentaire, et ce qui suit compte ;
    # LaTeXML n'écrit pas de commentaires, le style entier est retiré
    if "/*" in value:
        return None
    normal = _normal_css(value)
    if _unsafe(normal):
        return None
    if PINNED.search(normal):
        while PINNED.search(normal):  # « posposition:fixedition:fixed » : le retrait en recompose un
            normal = PINNED.sub("", normal)
        # rendu sous sa forme normale, que le navigateur relit : aucun échappement ni commentaire ne doit y rester
        # (« positi\\5c 6f n »), ni mot interdit recomposé par le retrait
        if "\\" in normal or "/*" in normal or _unsafe(normal):
            return None
        return normal
    return value


# ce qui fait reprendre un content.html enregistré : CDATA, déclaration, style échappé, commenté ou en position fixe,
# nom réservé de l'interface
_STORED_RISK = re.compile(r"<!|<\?|style\s*=\s*(\"[^\"]*|'[^']*)(\\|/\*|position\s*:\s*(?:fixed|sticky))"
                          r"|\bid\s*=\s*([\"'])\s*(?:" + "|".join(map(re.escape, RESERVED_IDS)) + r")\s*\3"
                          r"|\bid\s*=\s*[\"']\s*" + re.escape(RESERVED_ID_PREFIX)
                          + r"|\bclass\s*=\s*[\"'][^\"']*(?<![\w-])(?:" + "|".join(map(re.escape, RESERVED_CLASSES)) + r")(?![\w-])"
                          r"|\bhref\s*=\s*[\"']\s*#/", re.I)


def clean_stored(html):
    """Défense à la lecture d'un content.html déjà enregistré (avant ce nettoyage) : retire CDATA, déclarations et
    instructions, reprend les styles, et retire identifiants, classes et liens « #/ » réservés à l'interface (comme
    sanitize_document). Le plus souvent rien à faire : le texte lui-même est rendu, sans analyse (même objet)."""
    if not _STORED_RISK.search(html):
        return html
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.find_all(string=lambda s: isinstance(s, PreformattedString)):
        node.extract()
    for element in soup.find_all(True):
        for attr in [a for a in element.attrs if a.lower() in ("style", "id", "class", "href")]:
            value, key = element.attrs[attr], attr.lower()
            if key == "style":
                cleaned = _clean_style(str(value))
                if cleaned:
                    element.attrs[attr] = cleaned
                else:
                    del element.attrs[attr]
            elif key == "id" and (str(value).strip() in RESERVED_IDS or str(value).strip().startswith(RESERVED_ID_PREFIX)):
                del element.attrs[attr]
            elif key == "class":
                kept = [token for token in (value.split() if isinstance(value, str) else value) if token not in RESERVED_CLASSES]
                if kept:
                    element.attrs[attr] = kept
                else:
                    del element.attrs[attr]
            elif key == "href" and str(value).strip().startswith("#/"):
                del element.attrs[attr]
    return str(soup)


def _safe_href(href):
    if href.startswith("#/"):  # route de l'application, pas une ancre de l'article
        return None
    if href.startswith("#"):
        return href
    scheme = urlparse(href).scheme.lower()
    return href if scheme in ("http", "https", "mailto") else None


def _black_surface(element):
    """Groupe noir d'un seul tracé plein, sans contour : la surface hachurée que LaTeXML a remplie en noir."""
    if element is None or element.name != "g" or element.get("transform"):
        return False
    if str(element.get("fill", "")).strip().lower() not in ("#000000", "#000", "black"):
        return False
    shapes = element.find_all(True, recursive=False)
    return len(shapes) == 1 and shapes[0].name == "path" and "stroke:none" in str(shapes[0].get("style", "")).replace(" ", "")


def _repair_patterns(article):
    """Hachures TikZ des pages d'arXiv (LaTeXML de développement) : la définition du motif (<symbol> de sa tuile) ne
    se referme qu'à la fin du dessin. Tout ce qui suit la première hachure se trouve alors dans <defs>, invisible,
    sur arXiv aussi (étiquettes, traits) ; et la surface hachurée est remplie en noir, son groupe à motif restant vide.
    Le dessin est remis à sa place, la tuile copiée dans chaque motif (<use> n'est pas gardé), la surface rendue à son
    motif."""
    tiles = {}
    for pattern in article.find_all("pattern"):
        symbol = pattern.find("symbol", recursive=False)
        if symbol is None:
            continue
        children = [child for child in symbol.children if getattr(child, "name", None)]
        if not children:
            continue
        tile, rest = children[0], children[1:]
        anchor = pattern.find_parent("defs") or pattern
        for element in rest:  # remis après la définition, dans l'ordre
            anchor.insert_after(element.extract())
            anchor = element
        tiles[symbol.get("id")] = tile
        symbol.replace_with(tile.extract())
    definitions = {pattern.get("id"): pattern for pattern in article.find_all("pattern") if pattern.get("id")}
    for pattern in article.find_all("pattern"):
        base = definitions.get((pattern.get("href") or "").lstrip("#"))
        uses = pattern.find_all("use")
        if base is None or not uses:
            continue
        for use in uses:
            tile = tiles.get((use.get("href") or use.get("xlink:href") or "").lstrip("#"))
            if tile is None:
                use.decompose()
                continue
            use.replace_with(BeautifulSoup(str(tile), "html.parser"))
        for key in ("width", "height", "x", "y", "patternunits", "patterncontentunits", "patterntransform", "viewbox"):
            if base.get(key) and not pattern.get(key):
                pattern[key] = base[key]
        del pattern["href"]
    # surface hachurée : groupe noir d'un seul tracé plein (sans contour), juste avant (ou, sinon, juste après) un
    # groupe à motif resté sans tracé (vide, ou ne contenant qu'une nouvelle définition du motif pour sa couleur) ;
    # il prend le motif (ses autres attributs gardés), le groupe vide reste tel quel
    for group in article.find_all("g", attrs={"fill": re.compile(r"^url\(#pgfupat")}):
        if any(child.name != "defs" for child in group.find_all(True, recursive=False)):
            continue
        for neighbour in (group.find_previous_sibling(), group.find_next_sibling()):
            if _black_surface(neighbour):
                neighbour["fill"] = group["fill"]
                break
    # motif que rien n'emploie (réemploi d'un motif déjà défini) : la surface est le tracé qui suit sa définition
    used = {match for group in article.find_all("g", attrs={"fill": True})
            for match in re.findall(r"url\(#([^)]+)\)", group["fill"])}
    for pattern in article.find_all("pattern", id=re.compile(r"^pgfupat")):
        node = pattern.find_parent("defs")
        while node is not None and node.parent is not None and node.parent.name == "g" \
                and len(node.parent.find_all(True, recursive=False)) == 1:  # définition seule dans un <g>
            node = node.parent
        after = node.find_next_sibling() if node is not None else None
        if pattern["id"] not in used and _black_surface(after):
            after["fill"] = f"url(#{pattern['id']})"


def sanitize_document(html, base_url):
    """Renvoie (soupe nettoyée de l'article, liste des images [(nom local, url distante)])."""
    soup = BeautifulSoup(html, "html.parser")
    article = soup.select_one("article.ltx_document") or soup.select_one(".ltx_page_content")
    if article is None:
        raise ValueError("Pas de document LaTeXML dans la page")
    article = article.extract()
    fragment = BeautifulSoup("", "html.parser")
    fragment.append(article)

    for comment in fragment.find_all(string=lambda s: isinstance(s, PreformattedString)):
        comment.extract()
    for selector in NOISE_SELECTORS:
        for element in fragment.select(selector):
            element.decompose()
    _repair_patterns(fragment)
    _objects_to_images(fragment)

    assets = {}
    for element in list(fragment.find_all(True)):
        if element.decomposed:
            continue
        name = element.name.lower()
        if name in DROP_TAGS:
            element.decompose()
            continue
        if name not in ALLOWED_TAGS:
            element.unwrap()
            continue
        for attr in list(element.attrs):
            value = element.attrs[attr]
            key = attr.lower()
            if key not in ALLOWED_ATTRS:
                del element.attrs[attr]
            elif key == "id" and (str(value).strip() in RESERVED_IDS or str(value).strip().startswith(RESERVED_ID_PREFIX)):
                del element.attrs[attr]
            elif key == "class":
                tokens = value.split() if isinstance(value, str) else list(value)
                kept = [token for token in tokens if token not in RESERVED_CLASSES]
                if kept:
                    element.attrs[attr] = kept if isinstance(value, list) else " ".join(kept)
                else:
                    del element.attrs[attr]
            elif key == "clip-path" and not LOCAL_URL.fullmatch(str(value).strip()):
                del element.attrs[attr]
            elif key == "style":
                cleaned = _clean_style(str(value))
                if cleaned is None:
                    del element.attrs[attr]
                else:
                    element.attrs[attr] = cleaned
            elif key == "href":
                safe = _safe_href(str(value).strip())
                if safe is None:
                    del element.attrs[attr]
                else:
                    element.attrs[attr] = safe
                    if not safe.startswith("#"):
                        element.attrs["target"] = "_blank"
                        element.attrs["rel"] = "noopener noreferrer"
            elif key == "src":
                if name != "img":
                    del element.attrs[attr]
                    continue
                src = str(value).strip()
                if DATA_IMAGE.match(src):
                    continue
                remote = urljoin(base_url, _relative(src, base_url))
                if not arxiv_host(remote):
                    del element.attrs[attr]
                    continue
                local = hashlib.sha1(remote.encode()).hexdigest()[:16] + _extension(remote)
                assets[local] = remote
                element.attrs[attr] = "assets/" + local
    return fragment, sorted(assets.items())


def _objects_to_images(fragment):
    """arXiv insère parfois une figure SVG par <object data="figure.svg"> (2408.13940v4, figure 5) : l'<object> est
    retiré comme le reste, la figure deviendrait vide. Une simple image à la place (une SVG affichée par <img>
    n'exécute rien) ; un <object> qui ne désigne pas une image est retiré comme avant."""
    for element in fragment.find_all("object"):
        data = str(element.get("data", "")).strip()
        if not _extension(data):
            continue
        image = fragment.new_tag("img", src=data, alt="Refer to caption")
        for attr in ("id", "class", "style", "width", "height"):
            if element.get(attr):
                image[attr] = element[attr]
        element.replace_with(image)


def _relative(src, base_url):
    """Chemin d'image relatif à la page. arXiv écrit parfois « 2609.40232v1/figure.png » pour une page servie sans
    « / » final (…/html/2609.40232v1) : relatif au dossier /html/. L'adresse de base finit toujours par « / » (les
    pages qui écrivent « x1.png ») : sans ce préfixe, les deux formes mènent à la même image."""
    segment = urlparse(base_url).path.rstrip("/").rsplit("/", 1)[-1]
    if segment and src.startswith(segment + "/") and "://" not in src:
        return src[len(segment) + 1:]
    return src


def _extension(url):
    match = re.search(r"\.(png|jpe?g|gif|svg|webp)$", urlparse(url).path, re.I)
    return "." + match.group(1).lower() if match else ""
