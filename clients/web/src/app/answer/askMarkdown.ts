/**
 * A small, safe reader for the Markdown an Ask answer may carry: paragraphs, bullet and
 * numbered lists, **bold**, and `[S1]`-style citation tags. It returns plain data; the panel
 * renders it as React elements, so model text is never injected as HTML.
 */

export type AskInline =
  | { kind: "text"; text: string }
  | { kind: "bold"; text: string }
  | { kind: "cite"; label: string; numbers: number[] };

export type AskBlock =
  | { kind: "p"; inline: AskInline[] }
  | { kind: "ul" | "ol"; items: AskInline[][] };

const CITE = /\[(S\d+(?:\s*[,;]\s*S?\d+)*)\]/;
const INLINE = new RegExp(`${CITE.source}|\\*\\*([^*\\n]+)\\*\\*`, "g");
const BULLET = /^\s*(?:[-*•])\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;

export function parseAskInline(text: string): AskInline[] {
  const out: AskInline[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const at = match.index ?? 0;
    if (at > last) out.push({ kind: "text", text: text.slice(last, at) });
    if (match[1] !== undefined) {
      const numbers = [...match[1].matchAll(/\d+/g)].map((n) => Number(n[0]));
      out.push({ kind: "cite", label: match[1].replace(/\s+/g, ""), numbers });
    } else {
      out.push({ kind: "bold", text: match[2] ?? "" });
    }
    last = at + match[0].length;
  }
  if (last < text.length) out.push({ kind: "text", text: text.slice(last) });
  return out;
}

/** Blocks of an answer: blank lines split paragraphs; `-`, `*`, `1.` lines make lists. */
export function parseAskMarkdown(source: string): AskBlock[] {
  const blocks: AskBlock[] = [];
  let paragraph: string[] = [];
  let list: { kind: "ul" | "ol"; items: string[] } | null = null;
  const flushParagraph = () => {
    if (paragraph.length) blocks.push({ kind: "p", inline: parseAskInline(paragraph.join(" ")) });
    paragraph = [];
  };
  const flushList = () => {
    if (list) blocks.push({ kind: list.kind, items: list.items.map(parseAskInline) });
    list = null;
  };
  for (const raw of source.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    const bullet = BULLET.exec(line);
    const numbered = bullet ? null : NUMBERED.exec(line);
    const item = bullet ?? numbered;
    if (item) {
      flushParagraph();
      const kind = bullet ? "ul" : "ol";
      if (list && list.kind !== kind) flushList();
      if (!list) list = { kind, items: [] };
      list.items.push((item[1] ?? "").trim());
    } else if (list && /^\s+\S/.test(line)) {
      // An indented continuation belongs to the last list item.
      list.items[list.items.length - 1] += ` ${line.trim()}`;
    } else {
      flushList();
      paragraph.push(line.trim());
    }
  }
  flushParagraph();
  flushList();
  return blocks;
}

/** `S<n>` names the n-th entry (1-based) of the answer's `sources`; null when none. */
export function citedSource(sources: readonly string[], number: number): string | null {
  return Number.isInteger(number) && number >= 1 ? sources[number - 1] ?? null : null;
}
