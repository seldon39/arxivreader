// Markdown minimal et sûr pour les notes et les réponses de Claude : titres, listes, citations, code,
// tableaux, gras, italique, liens.
// Les formules ($…$, $$…$$, \(…\), \[…\]) sont laissées telles quelles pour MathJax.
// Tout le texte est échappé : seules les balises produites ici peuvent apparaître.

import { escapeHtml } from "./util.js";

const MATH = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\$[^$\n]+?\$|\\\([\s\S]+?\\\))/g;


function inline(text, math, refs) {
  let html = escapeHtml(text);
  // le code, le gras et l'italique ne doivent pas toucher à l'adresse d'un lien [texte](…) : ` * _ y sont codés (%60 %2A %5F)
  html = html.replace(/(\[[^\]]+\]\()(https?:\/\/[^\s)]+)\)/g, (_, head, url) => `${head}${url.replace(/[`*_]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase())})`);
  html = html.replace(/`([^`]+)`/g, (_, code) => `<code>${code}</code>`);
  html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/(^|[^\w*])\*([^*\s][^*]*?)\*(?!\w)/g, "$1<em>$2</em>");
  html = html.replace(/(^|[^\w])_([^_\s][^_]*?)_(?!\w)/g, "$1<em>$2</em>");
  html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
  if (refs) html = linkOutside(html, refs);
  return html.replace(/\u0000(\d+)\u0000/g, (_, i) => escapeHtml(math[Number(i)]));
}

// Renvois (« Lemma 2.3 », « (2.11) ») transformés en liens, hors balises, code et liens existants
function linkOutside(html, refs) {
  let depth = 0;
  return html.split(/(<[^>]+>)/).map((part) => {
    if (part.startsWith("<")) {
      if (/^<(code|a)\b/.test(part)) depth++;
      else if (/^<\/(code|a)>/.test(part)) depth--;
      return part;
    }
    return depth ? part : refs(part);
  }).join("");
}

const cells = (line) => line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());

export function markdownToHtml(source, { refs } = {}) {
  const math = [];
  const text = String(source || "").replace(MATH, (m) => `\u0000${math.push(m) - 1}\u0000`);
  const lines = text.split("\n");
  const out = [];
  let paragraph = [];
  // listes imbriquées : une pile, du niveau le plus haut au plus profond ; une sous-liste est rendue dans le
  // dernier élément de la liste qui la contient (retrait d'au moins deux espaces de plus)
  const lists = [];
  const flushParagraph = () => {
    if (paragraph.length) out.push(`<p>${inline(paragraph.join(" "), math, refs)}</p>`);
    paragraph = [];
  };
  const closeList = () => {
    const list = lists.pop();
    const start = list.start > 1 ? ` start="${list.start}"` : "";
    const html = `<${list.tag}${start}>${list.items.map((i) => `<li>${inline(i.text, math, refs)}${i.sub.join("")}</li>`).join("")}</${list.tag}>`;
    if (lists.length) lists[lists.length - 1].items.at(-1).sub.push(html);
    else out.push(html);
  };
  const flushList = () => { while (lists.length) closeList(); };
  const indentOf = (line) => line.match(/^[ \t]*/)[0].replace(/\t/g, "    ").length;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    // bloc de code, aussi en retrait (sous un élément de liste) : ce retrait est retiré de ses lignes ; même règle
    // dans splitBlocks (ai.js)
    const fence = line.match(/^([ \t]*)```(?!.*```)/);
    if (fence) {
      flushParagraph(); flushList();
      const code = [];
      const margin = fence[1].length;
      const closing = new RegExp(`^[ \\t]{0,${margin + 3}}\`\`\`(?!.*\`\`\`)`);
      while (++i < lines.length && !closing.test(lines[i])) code.push(lines[i].replace(new RegExp(`^[ \\t]{0,${margin}}`), ""));
      out.push(`<pre><code>${escapeHtml(code.join("\n").replace(/\u0000(\d+)\u0000/g, (_, k) => math[Number(k)]))}</code></pre>`);
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[i + 1] || "") && lines[i + 1].includes("-")) {
      flushParagraph(); flushList();
      const head = cells(line);
      const rows = [];
      i++;
      while (i + 1 < lines.length && /^\s*\|.*\|\s*$/.test(lines[i + 1])) rows.push(cells(lines[++i]));
      out.push(`<div class="md-table"><table><thead><tr>${head.map((c) => `<th>${inline(c, math, refs)}</th>`).join("")}</tr></thead>`
        + `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${inline(c, math, refs)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushParagraph(); flushList();
      out.push("<hr>");
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    const bullet = line.match(/^\s*[-*]\s+(.*)$/);
    const numbered = line.match(/^\s*(\d+)[.)]\s+(.*)$/);
    const quote = line.match(/^>\s?(.*)$/);
    if (heading) {
      flushParagraph(); flushList();
      const level = Math.min(6, heading[1].length + 3);
      out.push(`<h${level}>${inline(heading[2], math, refs)}</h${level}>`);
    } else if (bullet || numbered) {
      flushParagraph();
      const tag = bullet ? "ul" : "ol";
      const indent = indentOf(line);
      while (lists.length && indent < lists[lists.length - 1].indent) closeList();
      const top = lists[lists.length - 1];
      if (top && indent < top.indent + 2 && top.tag !== tag) closeList();  // même niveau, autre sorte de liste
      const current = lists[lists.length - 1];
      if (!current || indent >= current.indent + 2 || current.tag !== tag) {
        lists.push({ tag, indent, items: [], start: numbered ? Number(numbered[1]) : 1 });
      }
      lists[lists.length - 1].items.push({ text: bullet ? bullet[1] : numbered[2], sub: [] });
    } else if (quote) {
      flushParagraph(); flushList();
      out.push(`<blockquote>${inline(quote[1], math, refs)}</blockquote>`);
    } else if (!line.trim()) {
      flushParagraph(); flushList();
    } else if (lists.length && /^\s{2,}/.test(line)) {
      lists[lists.length - 1].items.at(-1).text += ` ${line.trim()}`;
    } else {
      flushList();
      paragraph.push(line.trim());
    }
  }
  flushParagraph(); flushList();
  return out.join("");
}
