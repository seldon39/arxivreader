// Onglet « Papiers liés » (à la manière de Connected Papers) : les articles les plus proches d'un article,
// d'après Semantic Scholar (références communes et co-citations), en liste et en graphe, avec à côté les
// travaux antérieurs (les plus cités par le graphe) et dérivés (ceux qui citent le plus d'articles du graphe).
// On choisit l'article par son lien arXiv, dans la bibliothèque, ou en le glissant dans le cadre.

import { api } from "./api.js";
import { assistantName, currentModel, modelLabel } from "./aiproviders.js";
import { getLanguage, t, tn } from "./i18n.js";
import { settings } from "./settings.js";
import { fileInFolder } from "./selection.js";
import { copyText, draggablePaper, droppedPapers, h, icons, mayBePaper, nativeBridge, navigation, openRoute, plainTitle, tidyTitle, toast, toastError, withMath } from "./util.js";
import { typesetTex } from "./math.js";

// dernier graphe et choix, gardés le temps de la session (retour depuis le lecteur : tout est là)
// `pending` : construction en cours (gardée si l'on quitte la page : le graphe s'affichera au retour)
// `ai` : assistant IA prêt (thèmes par l'IA) ; `aiBusy` : demande en cours (abandonnée quand on quitte la page)
const state = { query: "", graph: null, selected: null, tab: "graph", pending: null, expanded: false, color: savedColor(), theme: null,
  source: savedSource(), folded: savedFolded(), ai: null, aiAt: 0, aiBusy: null };
// couleur des articles : par thème (grappes calculées par le serveur) ou par année ; le choix est retenu, comme celui
// des thèmes affichés (automatiques ou de l'IA) et l'état plié de la légende des thèmes
function savedColor() { try { return localStorage.getItem("related.color") === "year" ? "year" : "theme"; } catch { return "theme"; } }
function saveColor(color) { try { localStorage.setItem("related.color", color); } catch { /* stockage indisponible */ } }
// Articles épinglés pour « Copier pour une IA » (toujours dans la sélection avec résumés), par graphe : préférence de
// ce lecteur, gardée dans le navigateur
function savedPins(arxivId) { try { const v = JSON.parse(localStorage.getItem(`related.pins.${arxivId}`) || "[]"); return Array.isArray(v) ? v.filter((x) => typeof x === "string") : []; } catch { return []; } }
function savePins(arxivId, pins) { try { if (pins.length) localStorage.setItem(`related.pins.${arxivId}`, JSON.stringify(pins)); else localStorage.removeItem(`related.pins.${arxivId}`); } catch { /* stockage indisponible */ } }
function savedSource() { try { return localStorage.getItem("related.themes") === "auto" ? "auto" : "ai"; } catch { return "ai"; } }
function saveSource(source) { try { localStorage.setItem("related.themes", source); } catch { /* stockage indisponible */ } }
function savedFolded() { try { return localStorage.getItem("related.themesFolded") === "1"; } catch { return false; } }
function saveFolded(folded) { try { localStorage.setItem("related.themesFolded", folded ? "1" : "0"); } catch { /* stockage indisponible */ } }
const themeName = (th) => (th.others ? t(th.general ? "related.theme.general" : "related.theme.others") : th.name || t("related.theme.around", { who: th.around }));
const themeColor = (graph, i) => (graph.shown[i].others ? "var(--theme-other)" : `var(--theme-${i})`);
// Thèmes affichés (couleurs, légende, liste, ligne de l'article) : ceux de l'IA si on les a et qu'on les préfère, sinon
// les automatiques. `graph.shown` : leur liste ; `n.shown` : le thème de chaque article du graphe.
function useThemes(graph) {
  const ai = state.source === "ai" && graph.aiThemes;
  graph.shown = ai ? graph.aiThemes.themes : graph.themes || [];
  for (const n of graph.nodes) n.shown = (ai ? n.aiTheme : n.theme) ?? null;
}
// L'assistant choisi est-il prêt (connecté, et avec un modèle) ? Demandé au serveur, gardé une minute pour cet
// assistant (un autre choisi dans les réglages entre-temps : demandé à nouveau)
async function loadAssistant() {
  const model = currentModel(settings);
  if (state.ai && state.ai.model === model && Date.now() - state.aiAt < 60000) return;
  let ready = false;
  if (model && model !== "local:") { // assistant local sans modèle choisi : rien à proposer
    try { ready = Boolean((await api.aiStatus()).loggedIn); } catch { ready = false; }
  }
  state.ai = { ready, model };
  state.aiAt = Date.now();
}
const TABS = { graph: "nodes", prior: "prior", derivative: "derivative" }; // onglet → liste du graphe
const SVG = "http://www.w3.org/2000/svg";
const W = 800;
const H = 460; // hauteur par défaut ; à côté de la liste, celle de la place disponible (graphHeight)

export async function renderRelated(root, arxivFromRoute = null) {
  const input = h("input", { class: "text-input", type: "text", value: state.query, spellcheck: "false", autocomplete: "off",
    placeholder: t("related.placeholder"), "aria-label": t("related.placeholder") });
  const build = h("button", { class: "button primary", type: "submit" }, t("related.build"));
  const pick = h("button", { class: "button", type: "button", "aria-haspopup": "menu" }, t("related.fromLibrary"), " ▾");
  // cadre pointillé : champ et boutons, et dessous, l'invitation à y glisser un article (le cadre reçoit le dépôt)
  const form = h("form", { class: "related-input" }, h("span", { class: "search-icon", html: icons.search }), input, pick, build,
    h("p", { class: "muted small related-drop-hint" }, t("related.dropHint")));
  const status = h("div", { class: "related-status", role: "status", "aria-live": "polite" });
  const result = h("div", { class: "related-result" });
  root.replaceChildren(h("section", { class: "related-page" },
    h("h1", {}, t("related.title")),
    h("p", { class: "related-lead" }, t("related.lead")),
    form, status, result));

  // Construction en arrière-plan sur le serveur : suivie chaque seconde (étape, lot), annulable
  const failure = (code) => Object.assign(new Error(code), { code });
  async function construct(pending, refresh) {
    let view = await api.related(pending.query, refresh);
    pending.id = view.id;
    while (view.state === "building") {
      if (pending.cancelled) { api.relatedCancel(view.id).catch(() => {}); throw failure("cancelled"); }
      pending.view = view;
      pending.onProgress?.(view);
      await new Promise((resolve) => setTimeout(resolve, 1000));
      if (pending.cancelled) throw failure("cancelled");
      view = await api.relatedStatus(view.id);
    }
    if (view.state === "done") return view.graph;
    throw failure(view.state === "error" ? view.code : view.state === "cancelled" ? "cancelled" : "interrupted");
  }

  function load(query, refresh = false) {
    state.query = query;
    input.value = query;
    state.aiBusy?.controller.abort(); // thèmes de l'IA du graphe précédent : abandonnés
    // une autre construction encore en cours (autre article) : annulée, elle n'occuperait plus que le quota
    if (state.pending) {
      state.pending.cancelled = true;
      if (state.pending.id) api.relatedCancel(state.pending.id).catch(() => {});
    }
    // la demande vit hors de la page : quittée puis rouverte, celle-ci retrouve la construction en cours
    const pending = { query, from: location.hash, cancelled: false };
    pending.promise = construct(pending, refresh);
    state.pending = pending;
    pending.promise.then((graph) => {
      if (state.pending !== pending) return;
      state.pending = null;
      state.graph = graph;
      state.theme = null;
      state.selected = null; // à l'ouverture, aucun article choisi (comme le graphe des dépendances)
    }, (error) => {
      if (state.pending !== pending) return;
      state.pending = null;
      pending.error = error;
    });
    follow(pending);
  }
  // affichage d'une construction (lancée ici ou avant de quitter la page)
  async function follow(pending) {
    build.disabled = true;
    const step = h("span", { class: "muted small related-step" });
    const cancel = h("button", { class: "button small-button", type: "button" }, t("related.cancel"));
    cancel.addEventListener("click", () => {
      pending.cancelled = true;
      if (pending.id) api.relatedCancel(pending.id).catch(() => {});
      cancel.disabled = true;
    });
    // liens pris chez OpenAlex (article récent, ou inconnu de Semantic Scholar) : la phrase principale le dit,
    // l'étape reste courte
    const label = document.createTextNode("");
    const building = () => ({ openalex: "related.buildingOpenalex", openalexAll: "related.buildingOpenalexAll" })[pending.openalex] || "related.building";
    const showStep = (view) => {
      if (view.step === "openalex" || view.step === "openalexAll") pending.openalex = view.step;
      label.textContent = t(building());
      const key = `related.step.${view.step}`;
      step.textContent = t(key) !== key ? t(key, { done: view.done, total: view.total }) : "";
    };
    pending.onProgress = showStep;
    label.textContent = t(building());
    if (pending.view) showStep(pending.view);
    status.replaceChildren(h("div", { class: "related-building" },
      h("span", { class: "busy" }, h("span", { class: "spinner" }), label), step, cancel));
    try { await pending.promise; } catch { /* erreur montrée ci-dessous */ }
    if (!mounted || (state.pending && state.pending !== pending)) return; // page quittée : l'adresse de la page ouverte ne change pas
    build.disabled = false;
    if (pending.error?.code === "cancelled") {
      const focused = status.contains(document.activeElement);
      status.replaceChildren(h("p", { class: "muted" }, t("related.cancelled")));
      if (focused) build.focus(); // le bouton « Annuler » disparu : le focus ne retombe pas sur la page
      return;
    }
    if (pending.error) {
      const code = pending.error.code || pending.error.message;
      const key = `related.error.${code}`;
      status.replaceChildren(h("p", { class: "notice" }, t(key) !== key ? t(key) : t("error.generic", { message: pending.error.message })));
      return;
    }
    status.replaceChildren();
    // adresse de la page : celle de ce graphe (retour du lecteur, changement de langue, « Partir de cet article »)
    const hash = `#/related/${encodeURIComponent(state.graph.origin.arxivId)}`;
    if (location.hash !== hash) history.replaceState(null, "", hash);
    navigation.listHash = hash;
    draw();
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (input.value.trim()) load(input.value.trim());
    else input.focus();
  });
  // article glissé (bibliothèque, feed, autre fenêtre, lien arXiv) sur le cadre
  form.addEventListener("dragover", (event) => {
    if (!mayBePaper(event)) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    form.classList.add("drop-target");
  });
  form.addEventListener("dragleave", (event) => { if (!form.contains(event.relatedTarget)) form.classList.remove("drop-target"); });
  form.addEventListener("drop", (event) => {
    event.preventDefault();
    form.classList.remove("drop-target");
    const paper = droppedPapers(event.dataTransfer).find((item) => item.arxivId);  // PDF importé : pas de graphe
    if (paper) load(paper.arxivId); else toast(t("library.drop.notPaper"), { error: true });
  });
  pick.addEventListener("click", () => libraryMenu(pick, form, (arxivId) => load(arxivId)));
  let mounted = true;
  let collapse = () => {}; // graphe agrandi : réduit quand on quitte la page
  let detachKeys = () => {};
  let refreshAiBar = () => {}; // barre « thèmes par l'IA » du graphe affiché
  let refitTop = () => {}; // graphe replacé si les barres du haut changent de hauteur
  let refitHeight = () => {}; // graphe du moment, à la hauteur de la fenêtre
  let refitting = 0;
  const onWindowResize = () => { cancelAnimationFrame(refitting); refitting = requestAnimationFrame(() => refitHeight()); };
  addEventListener("resize", onWindowResize);
  let refreshMarks = null; // graphe affiché : marques « dans la bibliothèque » remises à jour sans tout redessiner

  // ---- Résultat : en-tête, liste (onglets) et graphe, article choisi dessous ----
  function draw() {
    detachKeys(); // graphe précédent (agrandi) : ses touches ne restent pas sur la page
    const graph = state.graph;
    if (!graph) { result.replaceChildren(); return; }
    useThemes(graph);
    const o = graph.origin;
    const head = h("div", { class: "related-origin" },
      h("h2", {}, withMath(tidyTitle(o.title))),
      h("span", { class: "muted small", title: o.s2Unknown ? t("related.linksOpenalex.hint") : o.refsFrom === "openalex" ? t("related.refsOpenalex.hint") : null },
        [authorLine(o.authors), o.year, o.citationsCapped ? t("related.citationsCapped") : tn("related.citations", o.citations),
          tn("related.count", graph.nodes.length),
          o.s2Unknown ? t("related.linksOpenalex") : o.refsFrom === "openalex" ? t("related.refsOpenalex") : ""].filter(Boolean).join(" · ")),
      h("span", { class: "spacer" }),
      graph.builtAt && graph.nodes.length ? h("button", { class: "link-button small", type: "button", title: t("related.share.hint"),
        onclick: () => shareGraph(o.arxivId, graph.aiThemes && state.source === "ai" ? "ai" : "auto",
          savedPins(o.arxivId).filter((id) => graph.nodes.some((n) => n.id === id))) }, t("related.share")) : "",
      h("button", { class: "link-button small", type: "button", title: t("related.rebuildHint", { date: (graph.builtAt || "").slice(0, 10) }),
        onclick: () => load(o.arxivId, true) }, t("related.rebuild")));
    // références attendues d'OpenAlex non obtenues (refus, panne) : dit au-dessus du graphe (non gardé, à reconstruire)
    const failed = o.openalexFailed && h("p", { class: "notice" }, t(`related.openalexFailed.${o.openalexFailed}`));
    if (!graph.nodes.length) {
      result.replaceChildren(head, failed || h("p", { class: "empty" }, t("related.none")));
      return;
    }
    const tabs = h("div", { class: "segmented search-segmented related-tabs", role: "radiogroup", "aria-label": t("related.show") },
      Object.keys(TABS).map((key) => h("label", { title: t(`related.tabHint.${key}`) }, h("input", { type: "radio", name: "related-tab", value: key,
        checked: state.tab === key, onchange: () => { state.tab = key; drawList(); } }), t(`related.tab.${key}`))));
    const list = h("div", { class: "related-list" });
    const graphBox = h("div", { class: "related-graph" });
    const detail = h("div", { class: "related-detail", "aria-live": "polite" });
    // article choisi : du graphe, ou d'une des listes (antérieurs, dérivés) ; ceux qui lui sont liés ressortent
    const byId = new Map([...graph.nodes, ...(graph.prior || []), ...(graph.derivative || [])].map((x) => [x.id, x]));
    const chosen = () => byId.get(state.selected) || null; // aucun : rien n'est mis en avant
    const marks = () => {
      const n = chosen();
      for (const item of list.querySelectorAll(".related-item")) {
        const id = item.dataset.id;
        item.classList.toggle("on", id === n?.id);
        item.classList.toggle("linked", Boolean(n && (byId.get(id)?.links?.includes(n.id) || n.links?.includes(id))));
      }
    };
    const select = (id, fromGraph = false) => {
      state.selected = id;
      marks();
      drawDetail();
      highlight();
      if (fromGraph && id) list.querySelector(`.related-item[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
    };
    // thème choisi (légende ou en-tête de la liste) : les autres s'effacent, la liste montre son groupe
    const chooseTheme = (i) => {
      state.theme = state.theme === i ? null : i;
      draw();
      if (state.theme != null) root.querySelector(`.related-theme-head[data-theme="${state.theme}"]`)?.scrollIntoView({ block: "nearest" });
    };
    function drawList() {
      const shown = graph[TABS[state.tab]] || [];
      if (!shown.length) {
        list.replaceChildren(h("p", { class: "muted small related-empty" }, t(`related.emptyTab.${state.tab}`)));
        return;
      }
      const themed = state.tab === "graph" && state.color === "theme" && graph.shown.length;
      const order = themed ? graph.shown.flatMap((th, i) => shown.filter((n) => n.shown === i)) : shown;
      const card = (n) => {
        // titre : un lien (pour le glisser sur un dossier) qui choisit l'article ; sans arXiv, l'élément se choisit au clavier
        const title = n.arxivId ? h("a", { class: "related-item-title", href: `https://arxiv.org/abs/${n.arxivId}`,
          onclick: (e) => { e.preventDefault(); e.stopPropagation(); select(n.id); } }, withMath(tidyTitle(n.title)))
          : h("span", { class: "related-item-title" }, withMath(tidyTitle(n.title)));
        const item = h("div", { class: `related-item${n.id === state.selected ? " on" : ""}`, dataset: { id: n.id }, onclick: () => select(n.id),
          tabindex: n.arxivId ? null : 0, onkeydown: (e) => { if (!n.arxivId && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(n.id); } } }, title,
          h("span", { class: "muted small" }, [authorLine(n.authors), n.year, tn("related.citations", n.citations), relation(n)].filter(Boolean).join(" · "),
            n.libraryId ? h("span", { class: "related-in-library" }, ` · ${t("related.inLibrary")}`) : "",
            savedPins(graph.origin.arxivId).includes(n.id) ? h("span", { class: "related-pinned" }, ` · ${t("related.pinned")}`) : ""));
        // glissé (par son titre) sur un dossier de la bibliothèque, comme les cartes du feed
        return draggablePaper(item, { arxivId: n.arxivId, paperId: n.libraryId, title: n.title });
      };
      if (!themed) {
        list.replaceChildren(...order.map(card));
      } else {
        // un bloc par thème : son titre reste en haut tant que le bloc défile, puis part avec lui (sans bloc, les titres
        // collés s'empilaient et un titre long dépassait sous le suivant, plus court)
        list.replaceChildren(...graph.shown.map((th, i) => [th, i, order.filter((n) => n.shown === i)]).filter(([, , papers]) => papers.length)
          .map(([th, i, papers]) => h("div", { class: "related-theme-group" },
            h("button", { type: "button", class: `related-theme-head${state.theme === i ? " on" : ""}`, "data-theme": i,
              "aria-pressed": String(state.theme === i), onclick: () => chooseTheme(i) },
              h("i", { style: `background: ${themeColor(graph, i)}` }), h("span", {}, themeName(th)), h("span", { class: "muted small" }, String(th.count))),
            ...papers.map(card))));
      }
      marks();
      typesetTex([list]);
    }
    // épingle (articles du graphe seulement : la sélection avec résumés se fait parmi eux)
    function pinButton(n) {
      if (!graph.nodes.some((x) => x.id === n.id)) return [];
      const pins = savedPins(graph.origin.arxivId), on = pins.includes(n.id);
      return [h("button", { class: "button small-button related-pin", type: "button", "aria-pressed": String(on), title: t("related.pin.hint"),
        onclick: () => {
          savePins(graph.origin.arxivId, on ? pins.filter((x) => x !== n.id) : [...pins, n.id]);
          drawList();
          drawDetail();
        } }, t(on ? "related.unpin" : "related.pin"))];
    }
    function drawDetail() {
      const n = chosen();
      if (!n) { // rien de choisi : une invitation, sans panneau vide
        detail.replaceChildren(h("p", { class: "muted small related-pick" }, t("related.pick")));
        return;
      }
      detail.replaceChildren(
        h("h3", {}, withMath(tidyTitle(n.title))),
        h("p", { class: "muted small" }, [n.authors.join(", "), n.year, tn("related.citations", n.citations),
          n.links ? relation(n) : t("related.closeness", { shared: n.coupling, cocited: n.cocited })].filter(Boolean).join(" · ")),
        graph.shown.length && n.shown != null ? h("p", { class: "small related-theme-line" }, h("i", { style: `background: ${themeColor(graph, n.shown)}` }),
          t("related.theme.line", { name: themeName(graph.shown[n.shown]) })) : "",
        h("div", { class: "related-actions" }, ...actions(n, () => { drawList(); drawDetail(); highlight(); }), ...pinButton(n)));
      if (!mounted) return;
      typesetTex([detail]);
    }
    // graphe : dessiné une fois la page en place, à la hauteur disponible (voir mountGraph)
    let svg = null, highlight = () => {}, zoomBy = () => {}, fit = () => {};
    // agrandi : le graphe occupe la fenêtre, l'article choisi reste à droite ; zoom par les boutons ou + − 0
    const grid = h("div", { class: "related-grid" });
    const tool = (icon, label, onclick) => h("button", { class: "icon-button", type: "button", title: label, "aria-label": label, html: icons[icon], onclick });
    const expand = tool("expand", t("related.expand"), () => setExpanded(!state.expanded));
    // agrandi : le reste de la page (couvert) devient inerte, le Tab reste dans le graphe et l'article choisi
    const covered = () => [document.querySelector(".topbar"), ...root.querySelectorAll(".related-page > :not(.related-result), .related-origin, .related-side")];
    const setExpanded = (on) => {
      state.expanded = on;
      grid.classList.toggle("expanded", on);
      document.body.classList.toggle("related-expanded", on);
      for (const element of covered()) element?.toggleAttribute("inert", on);
      expand.innerHTML = icons[on ? "shrink" : "expand"];
      expand.title = t(on ? "related.shrink" : "related.expand");
      expand.setAttribute("aria-label", expand.title);
      expand.setAttribute("aria-expanded", String(on));
      document.removeEventListener("keydown", keys);
      if (on) document.addEventListener("keydown", keys);
    };
    const zoomKeys = { "+": () => zoomBy(1.25), "=": () => zoomBy(1.25), "-": () => zoomBy(0.8), "0": () => fit() };
    const keys = (event) => {
      if (!grid.isConnected) { document.removeEventListener("keydown", keys); return; }
      // touche déjà prise (menu des dossiers), réglages ouverts, champ de saisie : rien ici
      if (event.defaultPrevented || document.querySelector("dialog[open]") || event.metaKey || event.ctrlKey || event.altKey) return;
      if (event.target.closest?.("input, textarea, select, [contenteditable]")) return;
      const act = event.key === "Escape" ? () => setExpanded(false) : zoomKeys[event.key];
      if (!act) return;
      event.preventDefault();
      act();
    };
    graphBox.addEventListener("keydown", (event) => { // non agrandi : + − 0 quand le graphe a le focus
      if (state.expanded || event.metaKey || event.ctrlKey || event.altKey || !zoomKeys[event.key]) return;
      event.preventDefault();
      zoomKeys[event.key]();
    });
    collapse = () => setExpanded(false);
    detachKeys = () => document.removeEventListener("keydown", keys);
    // Légende des thèmes : repliable (elle couvre le bas du graphe, surtout agrandi) ; « dans la bibliothèque » reste visible
    const themeLegend = () => {
      const entries = h("div", { class: "related-themes-list", hidden: state.folded },
        ...graph.shown.map((th, i) => h("button", { type: "button", class: `related-theme${state.theme === i ? " on" : ""}`, "aria-pressed": String(state.theme === i),
          title: th.central ? t("related.theme.central", { title: plainTitle(byId.get(th.central)?.title || "") }) : "", onclick: () => chooseTheme(i) },
          h("i", { style: `background: ${themeColor(graph, i)}` }), themeName(th), h("span", { class: "muted" }, ` ${th.count}`))));
      const fold = h("button", { type: "button", class: "related-themes-toggle", "aria-expanded": String(!state.folded) },
        h("span", { class: "related-themes-caret", "aria-hidden": "true" }, "▾"), t("related.themes.title", { n: graph.shown.length }));
      fold.addEventListener("click", () => {
        state.folded = !state.folded;
        saveFolded(state.folded);
        entries.hidden = state.folded;
        fold.setAttribute("aria-expanded", String(!state.folded));
        legend.classList.toggle("folded", state.folded);
        mountGraph(true); // la légende a changé de taille : les articles qu'elle cacherait sont placés autour
      });
      const legend = h("div", { class: `related-legend related-themes${state.folded ? " folded" : ""}` }, fold, entries,
        h("span", { class: "related-legend-extra" }, h("i", { class: "legend-library" }), t("related.inLibrary")));
      return legend;
    };
    // Thèmes choisis par l'assistant IA : bouton (seulement si un assistant est prêt ; cliquer vaut consentement, rien n'est
    // envoyé avant), attente annulable, puis choix « Automatiques | IA » et « Refaire »
    const aiBar = h("div", { class: "related-ai" });
    const refreshAi = () => { fillAi(); refitTop(); };
    const fillAi = () => {
      if (!aiBar.isConnected) return; // graphe redessiné depuis
      const name = assistantName(settings);
      if (state.aiBusy) {
        const stop = h("button", { class: "related-ai-button", type: "button" }, t("related.cancel"));
        stop.addEventListener("click", () => state.aiBusy?.controller.abort());
        aiBar.replaceChildren(h("span", { class: "busy small" }, h("span", { class: "spinner" }), t("related.ai.busy", { ai: name })), stop);
        return;
      }
      // assistant prêt : « Thèmes par l'IA » ou « Refaire » ; sinon, des thèmes déjà faits restent au choix
      const ready = state.ai?.ready && state.ai.model === currentModel(settings);
      const ask = (label, hint) => h("button", { class: "related-ai-button", type: "button", title: hint, onclick: askAi }, label);
      const hint = t("related.ai.hint", { ai: name, n: graph.nodes.length });
      if (!graph.aiThemes) { aiBar.replaceChildren(...(ready ? [ask(t("related.ai.ask"), hint)] : [])); return; }
      aiBar.replaceChildren(
        h("div", { class: "segmented related-source", role: "radiogroup", "aria-label": t("related.ai.source"),
          title: t("related.ai.made", { model: modelLabel(graph.aiThemes.model), date: (graph.aiThemes.createdAt || "").slice(0, 10) }) },
          h("span", { class: "muted small" }, t("related.ai.source")),
          ...["auto", "ai"].map((key) => h("label", {}, h("input", { type: "radio", name: "related-source", value: key, checked: state.source === key,
            onchange: () => { state.source = key; state.theme = null; saveSource(key); draw(); } }), t(`related.ai.source.${key}`)))),
        ...(ready ? [ask(t("related.ai.redo"), hint)] : []));
    };
    async function askAi() {
      if (state.aiBusy || state.graph !== graph) return;
      const controller = new AbortController();
      state.aiBusy = { controller };
      refreshAi();
      try {
        const fresh = await api.relatedThemes(graph.origin.arxivId, currentModel(settings), getLanguage(), controller.signal);
        if (!mounted || state.graph !== graph) return;
        state.graph = fresh;
        state.source = "ai";
        saveSource("ai");
        state.color = "theme"; // colorié par année : les thèmes obtenus ne se verraient pas
        saveColor("theme");
        state.theme = null;
        state.aiBusy = null;
        draw();
      } catch (error) {
        if (error?.name === "AbortError" || !mounted) return; // renoncé (bouton « Annuler », page quittée)
        const key = `related.ai.error.${error?.code}`;
        if (t(key) !== key) toast(t(key), { error: true, duration: 8000 }); else toastError(error);
      } finally {
        if (state.aiBusy?.controller === controller) state.aiBusy = null;
        if (mounted) refreshAiBar(); // celle du graphe affiché : il a pu être redessiné pendant la demande
      }
    }
    refreshAiBar = refreshAi;
    graphBox.append(h("div", { class: "related-graph-tools" },
      tool("zoomOut", t("related.zoomOut"), () => zoomBy(0.8)), tool("zoomIn", t("related.zoomIn"), () => zoomBy(1.25)),
      tool("fit", t("related.fit"), () => fit()), expand),
      h("div", { class: "related-top" }, graph.shown.length ? h("div", { class: "segmented related-color", role: "radiogroup", "aria-label": t("related.color") },
        h("span", { class: "muted small" }, t("related.color")),
        ...["theme", "year"].map((key) => h("label", {}, h("input", { type: "radio", name: "related-color", value: key,
          checked: state.color === key, onchange: () => { state.color = key; state.theme = null; saveColor(key); draw(); } }), t(`related.color.${key}`)))) : "", aiBar),
      state.color === "theme" && graph.shown.length ? themeLegend() :
      h("div", { class: "related-legend" },
      // couleur selon l'année : barre du plus ancien au plus récent du graphe (comme shade, dans renderGraph)
      ...(() => {
        const years = graph.nodes.map((n) => n.year).filter(Boolean);
        if (years.length < 2 || Math.min(...years) === Math.max(...years)) {
          return [h("span", {}, h("i", { class: "legend-old" }), t("related.legend.old")), h("span", {}, h("i", { class: "legend-new" }), t("related.legend.new"))];
        }
        return [h("span", { class: "legend-years" }, h("b", {}, String(Math.min(...years))), h("i", { class: "legend-bar" }), h("b", {}, String(Math.max(...years))))];
      })(),
      h("span", {}, t("related.legend.size")), h("span", {}, h("i", { class: "legend-library" }), t("related.inLibrary"))));
    grid.append(h("div", { class: "related-side" }, tabs, list), graphBox, detail);
    result.replaceChildren(head, ...(failed ? [failed] : []), grid);
    setExpanded(state.expanded);
    drawList();
    drawDetail();
    // à côté de la liste, le graphe descend jusqu'au panneau de l'article choisi ; redessiné si la fenêtre change
    // assez de taille pour que cette hauteur change nettement
    let height = 0, band = 0;
    // barre de l'IA changée (bouton apparu, attente, choix) : si les barres du haut ont changé de hauteur, redessiné
    refitTop = () => {
      if (!svg || !graphBox.isConnected) return;
      if (Math.abs((legendCorner()?.band || 0) - band) > 8) mountGraph(true);
    };
    // coin de la légende (en bas à gauche), en unités du graphe : les articles n'y sont pas placés
    // band : hauteur des barres du haut (couleur, thèmes, zoom), qui passent sur deux lignes dans un cadre étroit
    const legendCorner = () => {
      const legend = graphBox.querySelector(".related-legend"), box = graphBox.getBoundingClientRect();
      if (!box.width) return null;
      const unit = W / box.width;
      const bottom = [...graphBox.querySelectorAll(".related-top, .related-graph-tools")].map((e) => e.getBoundingClientRect())
        .filter((r) => r.height && r.top - box.top < 40).reduce((most, r) => Math.max(most, r.bottom), box.top);
      const band = (bottom - box.top) * unit + 10;
      if (!legend) return { band };
      const rect = legend.getBoundingClientRect();
      return { right: (rect.right - box.left) * unit + 4, top: (box.bottom - rect.top) * unit + 4, band }; // top : hauteur depuis le bas
    };
    const mountGraph = (force = false) => {
      const wanted = graphHeight(grid, graphBox);
      if (svg && !force && Math.abs(wanted - height) < 24) return;
      height = wanted;
      const old = svg;
      const corner = legendCorner();
      band = corner?.band || 0;
      ({ svg, highlight, zoomBy, fit } = drawGraph(graph, chosen, select, height, corner));
      old?.remove();
      graphBox.prepend(svg);
    };
    mountGraph();
    let resizing = 0, width = grid.clientWidth;
    new ResizeObserver(() => { // largeur seulement (le panneau de l'article choisi change de hauteur d'un article à l'autre)
      if (state.expanded || !grid.isConnected || grid.clientWidth === width) return;
      width = grid.clientWidth;
      cancelAnimationFrame(resizing);
      resizing = requestAnimationFrame(mountGraph);
    }).observe(grid);
    refitHeight = () => { if (!state.expanded && grid.isConnected) mountGraph(); }; // fenêtre plus haute ou plus basse : écart d'au moins 24
    refreshMarks = () => { drawList(); drawDetail(); highlight(); };
    refreshAi();
    typesetTex([head]);
  }

  // Actions sur l'article choisi : lire, ajouter à la bibliothèque, ranger, repartir de lui
  function actions(n, refresh) {
    if (!n.arxivId) {
      return [h("a", { class: "button small-button", href: `https://www.semanticscholar.org/paper/${n.id}`, target: "_blank", rel: "noopener noreferrer" },
        h("span", { class: "button-icon", html: icons.external }), t("related.onS2"))];
    }
    const read = h("button", { class: "button small-button primary", type: "button" }, t("feed.read"));
    // toujours dans un nouvel onglet, affiché aussitôt : le graphe reste ouvert derrière
    read.addEventListener("click", async () => {
      const id = n.libraryId || n.readId;
      if (id) { openRoute(`#/paper/${encodeURIComponent(id)}`, true, true); return; }
      read.disabled = true;
      try {
        const paper = await api.importPaper(n.arxivId, false, { title: n.title, authors: n.authors || [] });
        n.readId = paper.id;
        // navigateur : pas de fenêtre ouverte après un await (bloquée), l'article s'ouvre dans cet onglet
        openRoute(`#/paper/${encodeURIComponent(paper.id)}`, Boolean(nativeBridge), true);
      } catch (error) { toastError(error); } finally { read.disabled = false; }
    });
    const add = h("button", { class: "button small-button", type: "button", disabled: Boolean(n.libraryId) },
      t(n.libraryId ? "related.inLibraryButton" : "feed.addToLibrary"));
    add.addEventListener("click", async () => {
      add.disabled = true;
      try {
        const paper = await api.quickAdd(n.arxivId, { title: n.title, authors: n.authors || [] });
        n.libraryId = n.readId = paper.id;
        toast(t("library.drop.addedLibrary", { title: shortTitle(n.title) }));
        refresh();
      } catch (error) { toastError(error); add.disabled = false; }
    });
    const file = h("button", { class: "button small-button", type: "button", "aria-haspopup": "menu", "aria-expanded": "false" }, h("span", { class: "button-icon", html: icons.folder }), t("select.file"));
    file.addEventListener("click", () => folderMenu(file, async (folder) => {
      file.disabled = true;
      try {
        await fileInFolder([{ arxivId: n.arxivId, paperId: n.libraryId, title: n.title }], folder);
        const papers = await api.papers();
        n.libraryId = papers.find((p) => p.arxiv_id === n.arxivId)?.id || n.libraryId;
        refresh();
      } catch (error) { toastError(error); } finally { file.disabled = false; }
    }));
    // son propre graphe, dans un nouvel onglet affiché aussitôt : celui-ci reste ouvert derrière
    const route = `#/related/${encodeURIComponent(n.arxivId)}`;
    const from = h("a", { class: "button small-button", href: route,
      onclick: (event) => { event.preventDefault(); openRoute(route, true, true); } }, t("related.startHere"));
    return [read, add, file, from];
  }

  const same = (a, b) => (a || "").replace(/^([a-z-]+)\.[A-Z]{2}\//, "$1/") === (b || "");
  // identifiant d'une demande (saisie libre : adresse arXiv, version, ancienne sous-catégorie)
  const askedId = (query) => query?.match(/[a-z-]+(?:\.[A-Z]{2})?\/\d{7}|\d{4}\.\d{4,5}/i)?.[0].replace(/\.[A-Z]{2}\//, "/") || query;
  // adresse d'un autre article que le graphe affiché et que la construction en cours : demandé (l'autre est annulée) ;
  // l'adresse d'où celle-ci a été lancée (autre article saisi dans le champ) est un retour sur la page
  if (arxivFromRoute && !same(arxivFromRoute, state.graph?.origin?.arxivId)
      && !(state.pending && (location.hash === state.pending.from || askedId(arxivFromRoute) === askedId(state.pending.query)))) load(arxivFromRoute);
  else if (state.pending) follow(state.pending); // construction lancée avant de quitter la page
  else {
    draw();
    if (state.graph) {
      const hash = `#/related/${encodeURIComponent(state.graph.origin.arxivId)}`;
      if (location.hash !== hash) history.replaceState(null, "", hash); // adresse de ce graphe
      navigation.listHash = hash;
      // retour sur la page : « dans la bibliothèque » remis à jour (graphe gardé par le serveur : pas de nouvelle requête)
      const shown = state.graph;
      if (shown.builtAt) { // graphe non gardé (incomplet) : pas reconstruit pour si peu
        api.related(shown.origin.arxivId, false, true).then(({ graph: fresh }) => {
          if (!fresh || !mounted || state.graph !== shown || state.pending) return; // plus gardé : rien (pas de reconstruction cachée)
          if (fresh.builtAt !== shown.builtAt) { state.graph = fresh; draw(); return; }
          // même graphe : seules les marques changent (zoom, défilement et menus restent)
          const marks = new Map([fresh.origin, ...fresh.nodes, ...(fresh.prior || []), ...(fresh.derivative || [])].map((x) => [x.id, x]));
          for (const paper of [shown.origin, ...shown.nodes, ...(shown.prior || []), ...(shown.derivative || [])]) {
            const now = marks.get(paper.id);
            if (now) { paper.libraryId = now.libraryId; paper.readId = now.readId; }
          }
          refreshMarks?.();
        }, () => {});
      }
    }
  }
  loadAssistant().then(() => { if (mounted) refreshAiBar(); });
  return () => { mounted = false; removeEventListener("resize", onWindowResize); collapse(); state.aiBusy?.controller.abort(); state.aiBusy = null; };
}

// lien avec l'article (graphe) ou avec le graphe (travaux antérieurs et dérivés)
const relation = (n) => (n.links ? tn(n.rel === "cite" ? "related.citesGraph" : "related.citedByGraph", n.links.length) : t(`related.rel.${n.rel}`));
const authorLine = (authors) => !authors?.length ? "" : authors.length > 3 ? `${authors.slice(0, 2).join(", ")} ${t("feed.etAl")}` : authors.join(", ");
const shortTitle = (title) => (title.length > 60 ? `${title.slice(0, 58)}…` : title);
const lastName = (name) => String(name || "").trim().split(/\s+/).at(-1) || "";

// Hauteur du graphe (unités du dessin, largeur W) : à côté de la liste, la place entre le haut de la liste et le
// panneau de l'article choisi ; en colonne unique (fenêtre étroite), la hauteur par défaut
// Hauteur du graphe (unités du dessin) : ce que la fenêtre laisse sous la barre du haut, une fois réservée la place du
// panneau de l'article choisi (DETAIL_ROOM, sa hauteur ordinaire : elle change d'un article à l'autre et ne doit pas
// redessiner le graphe). La liste, à gauche, s'étire ensuite sur toute la colonne (CSS) : elle ne compte pas ici.
const DETAIL_ROOM = 190;
// « Copier pour une IA » : le graphe gardé, mis en Markdown par le serveur (thèmes affichés, articles, sélection avec
// résumés : app/relatedshare.py), va dans le presse-papiers ; rien n'est envoyé à une IA. WebKit n'accepte l'écriture
// qu'à la suite du clic : la réponse est passée à ClipboardItem sous forme de promesse, sans l'attendre avant
async function shareGraph(arxivId, source, pins) {
  toast(t("related.share.busy"), { duration: 30000 }); // remplacé par le message suivant (attente possible de Semantic Scholar)
  const answer = api.relatedShare(arxivId, source, getLanguage(), pins);
  answer.catch(() => {}); // l'erreur est traitée plus bas
  const done = (data) => toast(t(!data.missing ? "related.share.done" : data.failed ? "related.share.failed" : "related.share.partial",
    { n: data.count, k: data.abstracts, missing: data.missing })
    + (data.unchecked ? ` ${t("related.share.unchecked")}` : data.flagged ? ` ${tn("related.share.flagged", data.flagged)}` : ""), { duration: 10000 });
  try {
    if (window.ClipboardItem && navigator.clipboard?.write) {
      await navigator.clipboard.write([new ClipboardItem({ "text/plain": answer.then((data) => new Blob([data.text], { type: "text/plain" })) })]);
      done(await answer);
      return;
    }
  } catch { /* refusé, ou réponse en erreur : repris ci-dessous */ }
  try {
    const data = await answer;
    await copyText(data.text);
    done(data);
  } catch (error) {
    toastError(error);
  }
}

function graphHeight(grid, box) {
  if (getComputedStyle(grid).gridTemplateColumns.split(" ").length < 2 || !box.clientWidth) return H;
  const bar = document.querySelector(".topbar")?.getBoundingClientRect().height || 0;
  const room = innerHeight - bar - 12 - DETAIL_ROOM - 12 - 16 - 2; // marges, écart avant le panneau, bordures du cadre
  return Math.round(Math.min(1.1 * W, Math.max(H, W * room / box.clientWidth)));
}

// Noms des points : « Nom année », avec a, b, c… pour deux articles qui s'écriraient pareil (« Charles 2014a »,
// « Charles 2014b »), dans l'ordre alphabétique des titres, comme dans une bibliographie
function labelsOf(nodes) {
  const base = (n) => `${lastName(n.authors?.[0])} ${n.year || ""}`.trim();
  const groups = new Map();
  for (const n of nodes) groups.set(base(n), [...(groups.get(base(n)) || []), n]);
  const names = new Map();
  for (const [label, same] of groups) {
    const sorted = same.length > 1 ? [...same].sort((a, b) => plainTitle(a.title).localeCompare(plainTitle(b.title), "en") || String(a.id).localeCompare(String(b.id), "en")) : same;
    sorted.forEach((n, i) => names.set(n.id, same.length > 1 ? `${label}${i < 26 ? String.fromCharCode(97 + i) : `-${i + 1}`}` : label));
  }
  return names;
}

// ---- Graphe : disposition par forces (rapprochés selon leur proximité), recentrée dans le cadre ----
function layout(graph, H, corner = null) {
  const nodes = [{ ...graph.origin, id: "__origin", origin: true }, ...graph.nodes.map((n) => ({ ...n }))];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  // tous les liens ; la disposition ne suit que ceux dessinés d'emblée (les plus forts de chaque article)
  const links = graph.edges.map(([a, b, s, drawn = 1]) => ({ a: byId.get(a), b: byId.get(b), s, drawn: Boolean(drawn) })).filter((l) => l.a && l.b);
  const origin = byId.get("__origin");
  for (const n of nodes) if (!n.origin) links.push({ a: origin, b: n, s: Math.max(1, n.score / 10), drawn: true });
  // départ déterministe : en spirale, les plus proches au centre
  nodes.forEach((n, i) => { const r = 30 + 14 * i, a = i * 2.4; n.x = Math.cos(a) * r; n.y = Math.sin(a) * r; });
  origin.x = origin.y = 0;
  for (let step = 0; step < 600; step++) {
    const cool = 1 - step / 700;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const p = nodes[i], q = nodes[j], dx = p.x - q.x, dy = p.y - q.y, d2 = dx * dx + dy * dy + 1, d = Math.sqrt(d2);
      const push = Math.min(5, 3000 / d2) * cool;
      p.x += dx / d * push; p.y += dy / d * push; q.x -= dx / d * push; q.y -= dy / d * push;
    }
    if (state.color === "theme" && graph.shown.length) { // même thème : un peu rapprochés (grappes lisibles)
      for (let i = 1; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
        const p = nodes[i], q = nodes[j];
        if (p.shown == null || p.shown !== q.shown) continue;
        const dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy) || 1, pull = Math.max(0, d - 90) * 0.004 * cool;
        p.x += dx / d * pull; p.y += dy / d * pull; q.x -= dx / d * pull; q.y -= dy / d * pull;
      }
    }
    for (const l of links) {
      if (!l.drawn) continue;
      const dx = l.b.x - l.a.x, dy = l.b.y - l.a.y, d = Math.hypot(dx, dy) || 1;
      const target = l.a.origin ? 320 / Math.sqrt(1 + l.s / 5) : 240 / Math.sqrt(1 + l.s / 4);
      const pull = (d - target) * 0.012 * cool;
      l.a.x += dx / d * pull; l.a.y += dy / d * pull; l.b.x -= dx / d * pull; l.b.y -= dy / d * pull;
    }
  }
  // nuage tourné pour que sa plus grande dimension soit horizontale (le cadre est plus large que haut)
  const mx = nodes.reduce((sum, n) => sum + n.x, 0) / nodes.length, my = nodes.reduce((sum, n) => sum + n.y, 0) / nodes.length;
  let sxx = 0, syy = 0, sxy = 0;
  for (const n of nodes) { const dx = n.x - mx, dy = n.y - my; sxx += dx * dx; syy += dy * dy; sxy += dx * dy; }
  const angle = -0.5 * Math.atan2(2 * sxy, sxx - syy), cos = Math.cos(angle), sin = Math.sin(angle);
  for (const n of nodes) { const dx = n.x - mx, dy = n.y - my; n.x = dx * cos - dy * sin; n.y = dx * sin + dy * cos; }
  const xs = nodes.map((n) => n.x), ys = nodes.map((n) => n.y);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  // recadré : le nuage, plutôt rond, est un peu étiré pour occuper le cadre, plus large que haut ; en haut, la place
  // des boutons (couleur, thèmes, zoom), qui ne cachent ainsi aucun article
  const top = Math.max(TOP, corner?.band || 0);
  const fx = (W - 110) / Math.max(1, x1 - x0), fy = (H - top - 48) / Math.max(1, y1 - y0);
  const kx = Math.min(fx, 1.5 * fy), ky = Math.min(fy, 1.5 * fx);
  for (const n of nodes) {
    n.x = 55 + (n.x - x0) * kx + (W - 110 - (x1 - x0) * kx) / 2;
    n.y = top + (n.y - y0) * ky + (H - top - 48 - (y1 - y0) * ky) / 2;
  }
  separate(nodes, (n) => radiusOf(n, graph.nodes.length), H, corner);
  return { nodes, links };
}

// Rayon d'un disque : selon les citations, réduit quand le graphe compte beaucoup d'articles (100 avec une clé d'API)
// pour que le nuage reste lisible dans le même cadre
const REFERENCE_COUNT = 40;
const TOP = 64; // bande du haut laissée aux boutons du graphe
const PINCH = 0.008; // rapidité du zoom au pincement du trackpad
function radiusOf(n, count) {
  if (n.origin) return 14;
  return (5 + Math.min(28, Math.sqrt(n.citations || 0) * 0.58)) * Math.max(0.75, Math.min(1, Math.sqrt(REFERENCE_COUNT / Math.max(1, count))));
}

// Disques écartés jusqu'à ne plus se chevaucher (le plus petit cède le plus), sans sortir du cadre ; déterministe
function separate(nodes, radius, H, corner = null) {
  const gap = 3;
  for (let pass = 0; pass < 400; pass++) {
    let touching = false;
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const p = nodes[i], q = nodes[j], rp = radius(p), rq = radius(q);
      let dx = q.x - p.x, dy = q.y - p.y, d = Math.hypot(dx, dy);
      const need = rp + rq + gap;
      if (d >= need) continue;
      touching = true;
      if (d < 1e-6) { const a = (i * 7 + j) * 2.4; dx = Math.cos(a); dy = Math.sin(a); d = 0; } else { dx /= d; dy /= d; }
      const move = need - d, share = rq * rq / (rp * rp + rq * rq); // part du déplacement faite par p
      p.x -= dx * move * share; p.y -= dy * move * share;
      q.x += dx * move * (1 - share); q.y += dy * move * (1 - share);
    }
    for (const n of nodes) { // dans le cadre (de la place dessous pour le nom)
      const r = radius(n);
      n.x = Math.min(W - r - 10, Math.max(r + 10, n.x));
      n.y = Math.min(H - r - 26, Math.max(r + Math.max(TOP - 22, corner?.band || 0), n.y));
      // pas sous la légende (coin bas gauche) : poussé au plus court, au-dessus ou à droite (nom compris)
      const left = n.x - Math.max(r, 32); // le nom, centré sous le disque, dépasse à gauche d'un petit disque
      if (corner?.right && left < corner.right && n.y + r + 16 > H - corner.top) {
        const up = n.y + r + 16 - (H - corner.top), right = corner.right - left;
        if (up <= right) n.y -= up; else n.x += right;
        touching = true;
      }
    }
    if (!touching) break;
  }
}

function drawGraph(graph, selected, select, H, corner = null) {
  const { nodes, links } = layout(graph, H, corner);
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.style.setProperty("--ratio", `${W} / ${H}`);
  svg.setAttribute("role", "group"); // les points restent atteignables (VoiceOver, clavier)
  svg.setAttribute("aria-label", t("related.graphLabel"));
  const el = (tag, attrs, parent) => { const e = document.createElementNS(SVG, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent?.append(e); return e; };
  const view = el("g", {}, svg);
  let zoom = 1, panX = 0, panY = 0;
  const years = graph.nodes.map((n) => n.year).filter(Boolean);
  const y0 = years.length ? Math.min(...years) : 2000, y1 = years.length ? Math.max(...years) : 2000;
  const shade = (n) => `color-mix(in srgb, var(--accent) ${Math.round(38 + 56 * (((n.year || y0) - y0) / Math.max(1, y1 - y0)))}%, var(--surface))`;
  const byTheme = state.color === "theme" && graph.shown.length;
  const fillOf = (n) => (n.origin ? "var(--accent)" : byTheme && n.shown != null ? themeColor(graph, n.shown) : shade(n));
  const dim = (n) => byTheme && state.theme != null && !n.origin && n.shown !== state.theme;
  const radius = (n) => radiusOf(n, graph.nodes.length);
  const names = labelsOf(nodes);
  // liens entre articles (ceux de l'article de départ ne sont pas dessinés : la distance les montre) ; les moins
  // forts n'apparaissent que pour l'article choisi
  const edgeLayer = el("g", {}, view);
  const lines = links.filter((l) => !l.a.origin).map((l) => ({ ...l, line: el("line", { x1: l.a.x, y1: l.a.y, x2: l.b.x, y2: l.b.y,
    class: `related-edge${l.drawn ? "" : " extra"}${dim(l.a) || dim(l.b) ? " theme-dim" : ""}`, "stroke-width": Math.min(2.4, 0.4 + l.s / 12), "vector-effect": "non-scaling-stroke" }, edgeLayer) }));
  const groups = new Map();
  const labels = [];
  for (const n of nodes) {
    const g = el("g", { class: `related-node${n.origin ? " origin" : ""}${n.libraryId ? " in-library" : ""}${dim(n) ? " theme-dim" : ""}`, tabindex: n.origin ? -1 : 0,
      ...(n.origin ? {} : { role: "button", "aria-label": `${plainTitle(n.title)}, ${n.year || "?"}` }) }, view);
    // couleur en style : WebKit (l'application) n'accepte pas var() dans l'attribut fill
    el("circle", { cx: n.x, cy: n.y, r: radius(n), style: `fill: ${fillOf(n)}`, "vector-effect": "non-scaling-stroke" }, g);
    if (!n.origin) { // pastille cochée en haut à droite : discrète, sans se confondre avec le contour de l'article choisi
      const r = radius(n), bx = n.x + r * 0.75, by = n.y - r * 0.75, br = Math.max(3.6, r * 0.42);
      const badge = el("g", { class: "library-badge" }, g);
      el("circle", { cx: bx, cy: by, r: br, "vector-effect": "non-scaling-stroke" }, badge);
      el("path", { d: `M ${bx - br * 0.45} ${by} l ${br * 0.32} ${br * 0.35} l ${br * 0.6} ${-br * 0.7}`, style: `stroke-width: ${br * 0.32}` }, badge);
    }
    const label = el("text", { x: n.x, "text-anchor": "middle" }, g);
    label.textContent = names.get(n.id);
    labels.push({ n, label, g });
    el("title", {}, g).textContent = `${plainTitle(n.title)} (${n.year || "?"})`;
    if (!n.origin) {
      g.addEventListener("click", () => select(n.id, true));
      g.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(n.id, true); } });
    }
    groups.set(n.id, g);
  }
  // choisi (ou, pour un travail antérieur ou dérivé, les articles du graphe qui lui sont liés), et « dans la
  // bibliothèque » (un article ajouté depuis le panneau prend aussitôt son cercle)
  const highlight = () => {
    const chosen = selected() || {}; // rien de choisi : aucun article ni lien mis en avant
    svg.classList.toggle("focus-links", Boolean(chosen.links)); // les autres articles s'effacent
    // liens de l'article choisi : tous, par-dessus les autres ; ses voisins ressortent
    const neighbours = new Set();
    for (const l of lines) {
      const on = !chosen.links && (l.a.id === chosen.id || l.b.id === chosen.id);
      l.line.classList.toggle("focus", on);
      if (on) { edgeLayer.append(l.line); neighbours.add(l.a.id === chosen.id ? l.b.id : l.a.id); }
    }
    for (const [id, g] of groups) {
      g.classList.toggle("selected", id === chosen.id);
      if (id !== "__origin") g.setAttribute("aria-pressed", String(id === chosen.id));
      g.classList.toggle("neighbour", neighbours.has(id));
      g.classList.toggle("linked", Boolean(chosen.links?.includes(id === "__origin" ? "origin" : id)));
      const paper = graph.nodes.find((n) => n.id === id);
      if (paper) g.classList.toggle("in-library", Boolean(paper.libraryId));
    }
    placeLabels();
  };
  // Noms : de taille fixe à l'écran (le zoom écarte les points, pas les lettres) ; un nom qui en chevaucherait un
  // autre, plus important, n'apparaît qu'au survol (sauf ceux de l'article de départ et du choisi). Ordre : l'article
  // de départ, le choisi, ses voisins, puis les plus cités.
  let placedAt = 0;
  function placeLabels(force = true) {
    const scale = zoom * (svg.getScreenCTM()?.a || 1); // pixels d'écran par unité du graphe
    if (!force && scale === placedAt) return;
    placedAt = scale;
    const kept = [];
    const rank = ({ n, g }) => (n.origin ? 4 : g.classList.contains("selected") ? 3 : g.classList.contains("neighbour") || g.classList.contains("linked") ? 2 : 0)
      * 1e6 + (n.citations || 0);
    const overlaps = (box) => kept.some((k) => box[0] < k[2] && k[0] < box[2] && box[1] < k[3] && k[1] < box[3]);
    for (const item of [...labels].sort((a, b) => rank(b) - rank(a))) {
      const { n, label } = item;
      const size = (n.origin ? 12 : 10) / scale;
      const r = radius(n), width = label.textContent.length * size * 0.58;
      label.style.fontSize = `${size}px`;
      // places essayées : dessous (l'habituelle), dessus, à droite, à gauche ; [x, ligne de base, ancrage, boîte]
      const places = [
        [n.x, n.y + r + size * 1.05, "middle"],
        [n.x, n.y - r - size * 0.35, "middle"],
        [n.x + r + size * 0.3, n.y + size * 0.35, "start"],
        [n.x - r - size * 0.3, n.y + size * 0.35, "end"],
      ].map(([x, y, anchor]) => {
        const left = anchor === "middle" ? x - width / 2 : anchor === "start" ? x : x - width;
        return [x, y, anchor, [left, y - size * 0.85, left + width, y + size * 0.2]];
      });
      const always = rank(item) >= 3e6; // l'article de départ, le choisi
      const place = places.find((p) => !overlaps(p[3])) || (always ? places[0] : null);
      const [x, y, anchor, box] = place || places[0]; // masquée (montrée au survol) : à sa place habituelle
      label.setAttribute("x", x);
      label.setAttribute("y", y);
      label.setAttribute("text-anchor", anchor);
      label.classList.toggle("minor", !place);
      if (place) kept.push(box);
    }
  }
  highlight(); // place aussi les noms
  // zoom au pincement (ou ⌘ + molette, ou boutons) et déplacement en faisant glisser le fond ; agrandi, le
  // défilement à deux doigts déplace aussi le graphe (la page, elle, ne défile plus)
  let labelsPending = false;
  const apply = () => {
    view.setAttribute("transform", `translate(${panX} ${panY}) scale(${zoom})`);
    if (!labelsPending) { labelsPending = true; requestAnimationFrame(() => { labelsPending = false; placeLabels(false); }); }
  };
  new ResizeObserver(() => placeLabels(false)).observe(svg); // affiché, agrandi, fenêtre redimensionnée
  // point de l'écran → coordonnées du graphe (le cadre agrandi garde les proportions, centré)
  const toView = (x, y) => { const m = svg.getScreenCTM(); return m ? new DOMPoint(x, y).matrixTransform(m.inverse()) : { x: W / 2, y: H / 2 }; };
  const unit = () => 1 / (svg.getScreenCTM()?.a || 1);
  const zoomAt = (mx, my, factor) => {
    const next = Math.min(6, Math.max(0.5, zoom * factor));
    panX = mx - (mx - panX) * (next / zoom); panY = my - (my - panY) * (next / zoom);
    zoom = next;
    apply();
  };
  const zoomBy = (factor) => zoomAt(W / 2, H / 2, factor);
  const fit = () => { zoom = 1; panX = panY = 0; apply(); };
  svg.addEventListener("wheel", (event) => {
    if (event.ctrlKey || event.metaKey) {
      event.preventDefault();
      const p = toView(event.clientX, event.clientY);
      // pincement (ctrlKey : petits écarts, ~150–200 pour un pincement complet, soit ×4 environ) ; ⌘ + défilement : écarts
      // de défilement, bien plus grands
      zoomAt(p.x, p.y, Math.exp(-event.deltaY * (event.ctrlKey && !event.metaKey ? PINCH : 0.0015)));
    } else if (svg.closest(".expanded")) {
      event.preventDefault();
      panX -= event.deltaX * unit(); panY -= event.deltaY * unit();
      apply();
    }
  }, { passive: false });
  let drag = null;
  svg.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest(".related-node")) return;
    drag = { x: event.clientX, y: event.clientY, panX, panY };
    svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove", (event) => {
    if (!drag) return;
    panX = drag.panX + (event.clientX - drag.x) * unit();
    panY = drag.panY + (event.clientY - drag.y) * unit();
    apply();
  });
  // clic dans le vide (le fond, pas un déplacement) : plus d'article choisi, comme dans le graphe des dépendances
  svg.addEventListener("pointerup", (event) => {
    if (drag && Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 4 && !event.target.closest(".related-node")) select(null);
    drag = null;
  });
  svg.addEventListener("pointercancel", () => { drag = null; });
  svg.addEventListener("lostpointercapture", () => { drag = null; });
  svg.addEventListener("dblclick", (event) => { if (!event.target.closest(".related-node")) fit(); });
  return { svg, highlight, zoomBy, fit };
}

// ---- Menus : articles de la bibliothèque, dossiers ----
let menuOpening = false;
async function libraryMenu(button, anchor, choose) {
  const open = anchor.querySelector(".related-menu");
  if (open) { open.remove(); return; } // second clic sur le bouton : fermé
  if (menuOpening) return;
  menuOpening = true;
  let papers;
  try { papers = await api.papers(); } catch (error) { toastError(error); return; } finally { menuOpening = false; }
  const filter = h("input", { class: "text-input", type: "search", placeholder: t("related.filterLibrary"), "aria-label": t("related.filterLibrary") });
  const items = h("div", { class: "related-menu-items" });
  const fold = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
  const fill = () => {
    const words = fold(filter.value).split(/\s+/).filter(Boolean);
    const shown = papers.filter((p) => p.arxiv_id && words.every((w) => fold(`${p.title} ${p.authors.join(" ")}`).includes(w))).slice(0, 60);
    items.replaceChildren(...(shown.length ? shown.map((p) => h("button", { class: "related-menu-item", type: "button",
      onclick: () => { close(); choose(p.arxiv_id); } }, h("span", {}, plainTitle(p.title)), h("span", { class: "muted small" }, authorLine(p.authors))))
      : [h("p", { class: "muted small" }, t("library.noMatch"))]));
  };
  filter.addEventListener("input", fill);
  const menu = h("div", { class: "related-menu", role: "menu" }, filter, items);
  const close = () => { menu.remove(); document.removeEventListener("pointerdown", outside); };
  const outside = (event) => { if (!menu.contains(event.target) && !button.contains(event.target)) close(); };
  menu.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); button.focus(); } });
  fill();
  anchor.append(menu);
  document.addEventListener("pointerdown", outside);
  filter.focus();
}

let closeFolderMenu = null;
async function folderMenu(button, choose) {
  const wasOpen = Boolean(button.parentElement.querySelector(".related-folder-menu"));
  closeFolderMenu?.();
  if (wasOpen) return; // second clic sur le bouton : fermé
  let folders;
  try { folders = await api.folders(); } catch (error) { toastError(error); return; }
  const menu = h("div", { class: "related-menu related-folder-menu", role: "menu" },
    folders.length ? folders.map((folder) => h("button", { class: "related-menu-item", type: "button", role: "menuitem",
      onclick: () => { close(); choose(folder); } }, h("span", {}, folder.name)))
      : h("p", { class: "muted small" }, t("select.noFolder")));
  // au-dessus du bouton (en dessous s'il n'y a pas la place : fiche en haut du graphe agrandi), dans la fenêtre
  // (ni coupé en bas de la page, ni au bord droit) ; replacé si la page défile ou si la fenêtre change
  const place = () => {
    const gap = 6;
    const margin = 8;
    const rect = button.getBoundingClientRect();
    const above = rect.top - gap - margin;
    const below = innerHeight - rect.bottom - gap - margin;
    const up = menu.scrollHeight <= above || above >= below;
    menu.style.maxHeight = `${Math.max(120, Math.min(360, up ? above : below))}px`;
    menu.style.top = `${up ? rect.top - gap - menu.offsetHeight : rect.bottom + gap}px`;
    menu.style.left = `${Math.max(margin, Math.min(rect.left, innerWidth - menu.offsetWidth - margin))}px`;
  };
  const close = () => {
    menu.remove();
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", outside);
    removeEventListener("scroll", place, true);
    removeEventListener("resize", place);
    closeFolderMenu = null;
  };
  const outside = (event) => { if (!menu.contains(event.target) && !button.contains(event.target)) close(); };
  menu.tabIndex = -1; // sans dossier (un simple message) : le menu prend le focus, Échap le ferme quand même
  menu.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); button.focus(); } });
  menu.addEventListener("focusout", (event) => { if (event.relatedTarget && !menu.contains(event.relatedTarget) && event.relatedTarget !== button) close(); });
  closeFolderMenu = close;
  button.parentElement.append(menu); // à côté du bouton : dans le graphe agrandi aussi (fenêtre de premier plan)
  place();
  addEventListener("scroll", place, true);
  addEventListener("resize", place);
  document.addEventListener("pointerdown", outside);
  button.setAttribute("aria-expanded", "true");
  (menu.querySelector("button") || menu).focus();
}
