// Figures TikZ (SVG de LaTeXML) : cadre blanc aux bords arrondis, couleurs d'origine.
// Les étiquettes (<foreignObject>) sont recalculées et posées en HTML au-dessus du dessin :
// Safari ignore les transformations SVG pour ce contenu et empile toutes les étiquettes dans un coin.
// MathJax ne compose pas les formules aux dimensions de TeX (plus hautes, parfois plus larges) : chaque
// étiquette est posée sur la ligne de base prévue par LaTeX, centrée dans sa boîte, et réduite si elle
// est plus large que la boîte, pour ne pas chevaucher les flèches et les points voisins.

const PADDING = 14;

// Matrice cumulée d'un élément jusqu'au <svg> (attributs transform), en unités du viewBox.
function matrixTo(svg, element) {
  let matrix = new DOMMatrix();
  for (let node = element; node && node !== svg; node = node.parentNode) {
    const own = node.transform?.baseVal?.consolidate?.();
    if (own) matrix = new DOMMatrix([own.matrix.a, own.matrix.b, own.matrix.c, own.matrix.d, own.matrix.e, own.matrix.f]).multiply(matrix);
  }
  return matrix;
}

// De combien LaTeXML a posé une matrice TikZ trop haut : TeX la pose sur la ligne de base de sa dernière rangée, dont la
// position est connue ; LaTeXML l'estimait. 0 pour ses versions récentes et nos conversions (latexml.py)
function matrixRaise(matrix) {
  const last = [...(matrix?.querySelectorAll(":scope > .ltx_tikzmatrix_row") || [])].pop();
  const [own, row] = [matrix, last].map((element) => element?.transform?.baseVal?.consolidate?.()?.matrix);
  return own && row && own.a === 1 && own.b === 0 && own.c === 0 && own.d === -1 ? own.f - row.f : 0;
}

function viewBoxScale(svg) {
  const box = svg.viewBox?.baseVal;
  const width = svg.getBoundingClientRect().width;
  return box && box.width ? width / box.width : 1;
}

// Formes du dessin (encadrés, cadres), en pixels depuis le coin du dessin : un paragraphe posé dans l'une y reste
function shapesOf(svg, scale) {
  const box = svg.viewBox?.baseVal;
  const shapes = [];
  for (const element of svg.querySelectorAll("path, rect")) {
    let bbox;
    try { bbox = element.getBBox(); } catch { continue; }
    if (bbox.width < 1 || bbox.height < 1) continue;
    const matrix = matrixTo(svg, element);
    const corners = [[bbox.x, bbox.y], [bbox.x + bbox.width, bbox.y], [bbox.x, bbox.y + bbox.height], [bbox.x + bbox.width, bbox.y + bbox.height]]
      .map(([x, y]) => matrix.transformPoint(new DOMPoint(x, y)));
    const xs = corners.map((p) => (p.x - (box?.x || 0)) * scale);
    const ys = corners.map((p) => (p.y - (box?.y || 0)) * scale);
    shapes.push({ left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) });
  }
  return shapes;
}

function layoutFigure(card) {
  const svg = card.querySelector(":scope > svg");
  const labels = card.querySelectorAll(":scope > .figure-label");
  const scale = viewBoxScale(svg);
  if (!scale) return; // dessin pas affiché (preuve repliée) : mis en page au dépliage, pas à la taille 0
  let shapes = null; // formes du dessin, calculées une fois par mise en page (seulement s'il y a un paragraphe)
  const box = svg.viewBox?.baseVal;
  let minX = 0;
  let minY = 0;
  let maxX = svg.getBoundingClientRect().width;
  let maxY = svg.getBoundingClientRect().height;
  // boîte de chaque étiquette dans le dessin (coordonnées affichées)
  const boxes = new Map([...labels].map((label) => {
    const { x, y, w, h } = label.geometry;
    const corners = [[x, y], [x + w, y], [x, y + h], [x + w, y + h]].map(([px, py]) => label.matrix.transformPoint(new DOMPoint(px, py)));
    const xs = corners.map((p) => p.x), ys = corners.map((p) => p.y);
    return [label, { boxLeft: (Math.min(...xs) - (box?.x || 0)) * scale, boxTop: (Math.min(...ys) - (box?.y || 0)) * scale,
      boxWidth: (Math.max(...xs) - Math.min(...xs)) * scale, boxHeight: (Math.max(...ys) - Math.min(...ys)) * scale }];
  }));
  for (const label of labels) {
    const { boxLeft, boxTop, boxWidth, boxHeight } = boxes.get(label);
    let fontSize = label.basePx * scale;
    label.style.fontSize = `${fontSize}px`;
    let left = boxLeft;
    let top = boxTop;
    const { metrics } = label;
    // Paragraphe (minipage, \parbox) : dans la plus petite forme qui le contient (encadré), avec la même marge à droite
    // qu'à gauche ; trop haut, police réduite (au plus d'un quart). LaTeXML compte parfois le texte plus large que
    // son encadré (arXiv le laisse déborder).
    let shape = null;
    let own = false; // paragraphe seul dans son encadré
    if (label.paragraph) {
      shapes ||= shapesOf(svg, scale);
      const around = shapes.filter((s) => s.left <= boxLeft + 1 && boxLeft < s.right && s.top <= boxTop + 1 && boxTop < s.bottom);
      shape = around.sort((p, q) => (p.right - p.left) * (p.bottom - p.top) - (q.right - q.left) * (q.bottom - q.top))[0];
      // aucune forme autour (légende posée à côté d'un tracé) : la largeur de TeX, ou jusqu'au bord du dessin
      // marge : celle de gauche, sauf si elle dépasse de loin celle de droite (légende posée à droite dans un grand cadre)
      const margin = shape ? Math.max(4, Math.min(boxLeft - shape.left,
        Math.max(shape.right - boxLeft - boxWidth, boxWidth / 10))) : 0;
      const room = shape ? Math.max(40, shape.right - margin - boxLeft) : Math.max(boxWidth, svg.getBoundingClientRect().width - boxLeft);
      shape ||= { left: 0, right: Infinity, top: 0, bottom: Infinity };
      for (const paragraph of label.querySelectorAll(".ltx_minipage, .ltx_parbox")) paragraph.style.maxWidth = `${room}px`;
      // forme propre au nœud (pas un grand cadre autour de plusieurs nœuds) : texte centré dedans, comme TikZ ;
      // police réduite seulement s'il n'y tient pas (LaTeXML compte mal la hauteur des paragraphes). Le nœud a à peu
      // près la largeur du texte (sa marge ne compte qu'à hauteur d'un quart de celle-ci) et sa hauteur (marge d'une
      // ligne au plus), ou bien TeX l'y a déjà posé à mi-hauteur (« minimum height »)
      const pad = Math.min(margin, boxWidth / 4);
      const snug = shape.right - shape.left < boxWidth * 1.5 + 2 * pad;
      // une autre étiquette-paragraphe dans la même forme : pas centrées (elles se superposeraient)
      const alone = ![...labels].some((other) => other !== label && other.paragraph && shape.left <= boxes.get(other).boxLeft + 1
          && boxes.get(other).boxLeft < shape.right && shape.top <= boxes.get(other).boxTop + 1 && boxes.get(other).boxTop < shape.bottom);
      own = alone && snug && (shape.bottom - shape.top < 2 * Math.max(boxHeight, label.offsetHeight) + 2 * Math.min(pad, fontSize)
        || Math.abs((boxTop - shape.top) - (shape.bottom - boxTop - boxHeight)) < boxHeight / 2);
      // dessin centré (\centering de la figure, repris par les nœuds de largeur fixée) : lignes centrées, sauf listes ;
      // aussi le titre au milieu d'un grand cadre, laissé à sa hauteur
      const middle = Math.abs((boxLeft - shape.left) - (shape.right - boxLeft - boxWidth)) < boxWidth / 10;
      label.classList.toggle("centered-text", alone && (snug || middle) && svg.classList.contains("ltx_centering") && !label.querySelector(".ltx_itemize, .ltx_enumerate, .ltx_description"));
      const bottom = own ? shape.bottom - 3 : shape.bottom - Math.min(margin, 6);
      const start = own ? () => shape.top + 3 : () => boxTop;
      const floor = fontSize * 0.75;
      for (let i = 0; i < 8 && start() + label.offsetHeight > bottom && fontSize > floor; i++) {
        fontSize = Math.max(floor, fontSize * 0.95);
        label.style.fontSize = `${fontSize}px`;
      }
    }
    if (metrics && boxWidth > 0 && !shape) {
      // plus large que la boîte de TeX : réduite d'autant ; plus de moitié en plus : LaTeXML n'a pas compté une partie
      // du texte (formule), l'étiquette garde sa taille et part du bord gauche de la boîte
      const width = label.offsetWidth;
      if (width > boxWidth * 1.02 && width <= boxWidth * 1.5) {
        fontSize *= boxWidth / width;
        label.style.fontSize = `${fontSize}px`;
      }
      left = width > boxWidth * 1.5 ? boxLeft : boxLeft + (boxWidth - label.offsetWidth) / 2;
      // ligne de base : à la hauteur prévue par TeX (hauteur / (hauteur + profondeur) de la boîte)
      const baseline = boxTop + boxHeight * (metrics.height / (metrics.height + metrics.depth || 1));
      top = baseline - label.baselineMark.offsetTop;
    }
    // paragraphe : posé par le haut de sa boîte, comme arXiv (par sa dernière ligne, l'écart d'interligne avec TeX
    // s'accumulerait en haut : texte trop bas, hors du cadre)
    if (shape) {
      left = own ? shape.left + (shape.right - shape.left - label.offsetWidth) / 2 : boxLeft;
      top = own ? shape.top + (shape.bottom - shape.top - label.offsetHeight) / 2 : boxTop;
    }
    // étiquette tournée (« \\subset » vertical d'un diagramme…) : centrée sur sa boîte, tournée du même angle
    const { a, b } = label.matrix;
    if (Math.abs(b) > 1e-6) {
      label.style.rotate = `${Math.atan2(b, a)}rad`;
      left = boxLeft + (boxWidth - label.offsetWidth) / 2;
      top = boxTop + (boxHeight - label.offsetHeight) / 2;
    }
    label.style.left = `${left}px`;
    label.style.top = `${top}px`;
    minX = Math.min(minX, left);
    minY = Math.min(minY, top);
    maxX = Math.max(maxX, left + label.offsetWidth);
    maxY = Math.max(maxY, top + label.offsetHeight);
  }
  // Le cadre englobe les étiquettes qui dépassent du dessin
  const extra = { left: -minX, top: -minY, right: maxX - svg.getBoundingClientRect().width, bottom: maxY - svg.getBoundingClientRect().height };
  card.style.padding = ["top", "right", "bottom", "left"].map((side) => `${PADDING + Math.max(0, Math.ceil(extra[side]))}px`).join(" ");
  card.style.setProperty("--shift-x", `${PADDING + Math.max(0, Math.ceil(extra.left))}px`);
  card.style.setProperty("--shift-y", `${PADDING + Math.max(0, Math.ceil(extra.top))}px`);
}

// Dessins que LaTeXML n'a pas su convertir (PSTricks… : une vraie taille, des étiquettes peut-être, mais rien de
// dessiné : ni trait ni image). À appeler sur le HTML d'origine, avant prepareFigures (qui sort étiquettes et
// images du dessin). Le dessin vide de taille nulle que LaTeXML met juste avant est compté avec lui.
const DRAWING = "path, line, rect, circle, ellipse, polygon, polyline, image, use, img";
export function emptyPictures(root) {
  // span.ltx_picture : environnement picture ou PSTricks ; les dessins TikZ (svg.ltx_picture), faits parfois de
  // seuls nœuds (texte sans trait), ne sont pas concernés
  return [...root.querySelectorAll(".ltx_picture:not(svg)")].filter((picture) => {
    const svg = picture.querySelector("svg");
    if (!svg || picture.querySelector(DRAWING)) return false;
    return Number(svg.getAttribute("width")) > 20 && Number(svg.getAttribute("height")) > 20;
  }).map((picture) => {
    const before = picture.previousElementSibling;
    const beforeSvg = before?.matches("svg") ? before : before?.querySelector("svg");
    const twin = before?.matches(".ltx_picture") && beforeSvg && !before.querySelector(DRAWING) && !Number(beforeSvg.getAttribute("width"));
    return twin ? [before, picture] : [picture];
  });
}

// Taille des figures rapportée au texte : LaTeXML donne leur largeur en pixels à 100 dpi, le texte de l'article est
// affiché plus grand que dans le PDF ; une figure y paraissait réduite. Largeur convertie en em d'après le corps du
// document (10pt par défaut) : même proportion que dans le PDF, suit A+/A−, bornée par la colonne (max-width).
// Image trop haute pour la fenêtre : hauteur bornée à 75 vh, largeur réduite d'autant (taille réelle : clic).
export function sizeToText(root, basePt = 10) {
  const pxPerEm = (basePt * 100) / 72.27;
  for (const element of root.querySelectorAll("svg.ltx_picture, img.ltx_graphics")) {
    const image = element.tagName.toLowerCase() === "img";
    if (image && element.closest("svg")) continue; // image placée dans un dessin : suit le dessin
    const raw = element.getAttribute("width") || "";
    if (!/^\d+(\.\d+)?$/.test(raw.trim())) continue; // largeur en pixels seulement (pas de pourcentage)
    const width = parseFloat(raw);
    if (!(width > 0)) continue;
    const em = `${(width / pxPerEm).toFixed(3)}em`;
    const height = image ? parseFloat(element.getAttribute("height")) : 0;
    // fenêtre basse : jamais moins de 20 em de large (sinon les étiquettes de l'image deviennent illisibles)
    element.style.width = height > 0 ? `min(${em}, max(${((75 * width) / height).toFixed(3)}vh, 20em))` : em;
  }
  // Boîtes de largeur fixée en pt (colonne p{…}, \parbox, minipage) : fixes à l'écran, trop étroites pour le texte
  // agrandi (mots et nombres coupés). En em, même proportion que dans le PDF ; pas les étiquettes d'un dessin (prepareFigures)
  // (LaTeXML d'arXiv : largeur sur la boîte ; LaTeXML local : sur le paragraphe .ltx_p de la cellule)
  for (const box of root.querySelectorAll(":is(.ltx_inline-block, .ltx_parbox, .ltx_minipage, .ltx_td .ltx_p)[style*='pt']")) {
    const width = parseFloat(box.style.width.match(/^([\d.]+)pt$/)?.[1]);
    if (width > 0 && !box.closest("svg")) box.style.width = `${(width / basePt).toFixed(3)}em`;
  }
  // LaTeXML local : largeur d'une colonne p{…} sur le paragraphe (boîte sans largeur), d'une colonne m{…}, b{…} sur la
  // cellule. Ramenée sur la boîte de la cellule, comme sur arXiv (une seule règle : latexml.css, colonne p{…})
  for (const box of root.querySelectorAll(":is(.ltx_td, .ltx_th) > .ltx_inline-block:not([style*='width'])")) {
    const width = box.querySelector(":scope > .ltx_p")?.style.width;
    if (!width || box.parentElement.style.width || box.closest("svg")) continue; // m{…}, b{…} : largeur sur la cellule
    box.style.width = width;
    for (const paragraph of box.querySelectorAll(":scope > .ltx_p")) if (paragraph.style.width === width) paragraph.style.removeProperty("width");
  }
  for (const cell of root.querySelectorAll(":is(.ltx_td, .ltx_th)[style*='width']")) {
    const width = parseFloat(cell.style.width.match(/^([\d.]+)pt$/)?.[1]);
    if (width > 0 && !cell.closest("svg")) cell.style.width = `${(width / basePt).toFixed(3)}em`;
  }
}

export function prepareFigures(root) {
  const cards = [];
  for (const svg of root.querySelectorAll("svg.ltx_picture")) {
    // dessin posé sur la page et non dans le texte (TikZ « remember picture, overlay » : mention en bas de la première
    // page d'un chapitre…) : LaTeXML en fait un dessin de 1 × 1 sans trait, dont le texte tomberait n'importe où
    // dans le paragraphe ; arXiv ne le montre pas non plus
    if (Number(svg.getAttribute("width")) <= 1 && Number(svg.getAttribute("height")) <= 1 && !svg.querySelector(DRAWING)) {
      svg.classList.add("figure-overlay");
      continue;
    }
    const card = document.createElement("span");
    card.className = "figure-card";
    // Dessin centré dans la source (\centering, diagramme seul sur sa ligne) : bloc centré, sans retrait
    // de paragraphe, même quand LaTeXML l'a placé dans une boîte en ligne (ltx_inline-block)
    if (svg.classList.contains("ltx_centering")) {
      card.classList.add("centered");
      const box = svg.parentElement?.closest(".ltx_inline-block");
      // seul dans sa boîte (aucun texte à côté), et pas une minipage ni une boîte de largeur fixée (côte à côte)
      const textOutside = box && box.textContent.replace(svg.textContent, "").trim();
      const sideBySide = box && (box.closest(".ltx_minipage") || /width/.test(box.getAttribute("style") || ""));
      if (box && !textOutside && !sideBySide) box.classList.add("figure-block");
    }
    // dans une cellule d'équation (diagramme numéroté) : la cellule prend la largeur de son
    // contenu, une largeur en % du dessin y vaudrait 0 ; le dessin garde sa largeur, bornée par la colonne
    if (svg.closest(".ltx_eqn_cell")) card.classList.add("in-cell");
    svg.replaceWith(card);
    card.append(svg);
    for (const fo of svg.querySelectorAll("foreignObject")) {
      const label = document.createElement("span");
      label.className = "figure-label";
      label.matrix = matrixTo(svg, fo);
      // Cellule d'un diagramme (tikz-cd, matrice TikZ) : les anciennes versions de LaTeXML posent la matrice trop
      // haut (nœuds au-dessus des flèches qui en partent)
      const raised = matrixRaise(fo.closest(".ltx_tikzmatrix_col")?.closest(".ltx_tikzmatrix"));
      if (raised) label.matrix = label.matrix.multiply(new DOMMatrix().translate(0, raised));
      label.geometry = {
        x: fo.x?.baseVal?.value || 0,
        y: fo.y?.baseVal?.value || 0,
        w: fo.width?.baseVal?.value || 0,
        h: fo.height?.baseVal?.value || 0,
      };
      const style = fo.getAttribute("style") || "";
      const size = style.match(/font-size:\s*([\d.]+)pt/);
      label.basePx = size ? parseFloat(size[1]) * (4 / 3) : 13.33;
      // dimensions de l'étiquette selon TeX (en em) ; seulement pour une étiquette ni tournée ni inclinée
      const em = (name) => parseFloat(style.match(new RegExp(`--ltx-fo-${name}:\\s*([\\d.]+)em`))?.[1]);
      const upright = Math.abs(label.matrix.b) < 1e-6 && Math.abs(label.matrix.c) < 1e-6;
      if (upright && em("height") >= 0 && em("depth") >= 0) label.metrics = { height: em("height"), depth: em("depth") };
      label.append(...fo.childNodes);
      label.paragraph = Boolean(label.querySelector(".ltx_minipage, .ltx_parbox"));
      // largeur d'une boîte en pt (\parbox) : en em, pour suivre l'échelle du dessin comme le reste de l'étiquette
      for (const box of label.querySelectorAll(":is(.ltx_minipage, .ltx_parbox)[style*='pt']")) {
        const width = box.style.width.match(/^([\d.]+)pt$/);
        if (width) box.style.width = `${(parseFloat(width[1]) / (label.basePx * 0.75)).toFixed(3)}em`;
      }
      // repère de hauteur nulle posé sur la ligne de base du texte
      label.baselineMark = document.createElement("span");
      label.baselineMark.className = "figure-baseline";
      label.append(label.baselineMark);
      fo.remove();
      card.append(label);
    }
    cards.push(card);
  }
  return cards;
}

export function layoutFigures(cards) {
  // Deux passes : l'agrandissement du cadre peut réduire l'échelle du dessin dans une colonne étroite
  for (let pass = 0; pass < 2; pass++) cards.forEach((card) => { if (card.isConnected) layoutFigure(card); });
}

// Copie d'une figure (agrandie, aperçu, fiche) : propriétés de mise en page des étiquettes, que cloneNode ne recopie pas
export function copyCard(card, copy) {
  const originals = card.querySelectorAll(":scope > .figure-label");
  copy.querySelectorAll(":scope > .figure-label").forEach((label, i) => {
    Object.assign(label, { matrix: originals[i].matrix, geometry: originals[i].geometry, basePx: originals[i].basePx,
      metrics: originals[i].metrics, paragraph: originals[i].paragraph, baselineMark: label.querySelector(":scope > .figure-baseline") });
  });
}

// Figures copiées dans `root` : étiquettes à la taille de la copie, reprises quand sa largeur change (volet redimensionné,
// ou ouvert après coup)
export function followCopies(root) {
  const cards = [...root.querySelectorAll(".figure-card")];
  if (!cards.length) return;
  let width = 0;
  new ResizeObserver(() => {
    if (root.clientWidth === width) return;
    width = root.clientWidth;
    layoutFigures(cards);
  }).observe(root);
}

// ---------- Figure en grand ----------
// Fenêtre superposée (<dialog> modal) : l'article reste visible, grisé, derrière ; × , Échap ou un clic
// sur le fond la ferment. Un dessin TikZ est recopié puis remis en page à la nouvelle taille
// (ses étiquettes HTML sont recalculées) ; une image est simplement agrandie.
export function openFigure(target, { closeLabel = "Close", onLink = null } = {}) {
  const opener = document.activeElement;
  const figure = target.closest(".ltx_figure");
  const caption = figure?.querySelector(".ltx_caption");
  const frame = document.createElement("div");
  frame.className = "figure-viewer-frame";
  let card = null;
  if (target.matches(".figure-card")) {
    card = target.cloneNode(true);
    copyCard(target, card);
    card.classList.remove("centered");
    frame.append(card);
  } else {
    const image = target.cloneNode(true);
    image.removeAttribute("width");
    image.removeAttribute("height");
    image.style.removeProperty("width"); // largeur en em de l'article (sizeToText) : ici, la taille naturelle
    image.className = "figure-viewer-image";
    frame.append(image);
  }
  const close = document.createElement("button");
  close.type = "button";
  close.className = "icon-button figure-viewer-close";
  close.title = closeLabel;
  close.setAttribute("aria-label", closeLabel);
  close.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.4 5 12 10.6 17.6 5 19 6.4 13.4 12l5.6 5.6-1.4 1.4L12 13.4 6.4 19 5 17.6 10.6 12 5 6.4z"/></svg>';
  const dialog = document.createElement("dialog");
  dialog.className = "figure-viewer";
  // police de l'article (réglage du lecteur) : la fenêtre est hors de l'article
  const font = target.closest("[data-paper-font]")?.dataset.paperFont;
  if (font) dialog.dataset.paperFont = font;
  dialog.setAttribute("aria-label", caption?.textContent.trim().slice(0, 120) || closeLabel);
  dialog.append(close, frame);
  if (caption) {
    const text = caption.cloneNode(true);
    text.classList.add("figure-viewer-caption");
    dialog.append(text);
  }
  close.addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close(); // clic sur le fond
    else if (event.target.closest?.('a[href^="#"]')) { // renvoi dans la légende ou une étiquette : on y va
      dialog.close();
      onLink?.(event);
    }
  });
  dialog.addEventListener("keydown", (event) => { if (event.key === "Escape") event.stopPropagation(); }); // ferme la figure seule
  dialog.addEventListener("close", () => {
    removeEventListener("resize", fit);
    dialog.remove();
    opener?.focus?.({ preventScroll: true });
  });
  document.body.append(dialog);
  dialog.showModal();
  close.focus();

  // dessin agrandi pour tenir dans la fenêtre (marges, légende et bouton compris)
  function fit() {
    if (!card) return;
    const svg = card.querySelector(":scope > svg");
    const box = svg.viewBox?.baseVal;
    if (!box?.width) return;
    // place disponible (marges du cadre et étiquettes qui débordent du dessin comprises)
    const room = { w: Math.min(innerWidth * 0.96, 1480) - 130, h: innerHeight * 0.92 - 150 - (caption ? 60 : 0) };
    const width = Math.max(120, Math.min(room.w, (room.h * box.width) / box.height));
    svg.style.width = `${Math.round(width)}px`;
    svg.style.maxWidth = "none";
    layoutFigures([card]);
    // étiquettes débordant du dessin : le cadre s'élargit ; s'il dépasse la fenêtre, le dessin rétrécit d'autant
    const over = card.getBoundingClientRect().width - frame.clientWidth;
    if (over > 0) {
      svg.style.width = `${Math.max(100, Math.round(width - over - 2))}px`;
      layoutFigures([card]);
    }
  }
  fit();
  addEventListener("resize", fit);
}
