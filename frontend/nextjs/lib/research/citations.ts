const LINK_START = /\[([^\]]+)\]\((<)?(https?:\/\/)/y;
const ANGLE_DESTINATION_END = /[^\s<>]+>\)/y;

interface Link {
  label: string;
  url: string;
  end: number;
}

// A page name like Mercury_(planet) has its own closing parenthesis before the link's.
function readLink(markdown: string, start: number): Link | undefined {
  LINK_START.lastIndex = start;
  const match = LINK_START.exec(markdown);
  if (!match) return;

  const [, label, angleBracket, scheme] = match;
  const urlStart = LINK_START.lastIndex - scheme.length;
  if (angleBracket) {
    ANGLE_DESTINATION_END.lastIndex = LINK_START.lastIndex;
    if (!ANGLE_DESTINATION_END.test(markdown)) return;
    const end = ANGLE_DESTINATION_END.lastIndex;
    return { label, url: markdown.slice(urlStart, end - 2), end };
  }

  let depth = 1;
  for (let i = LINK_START.lastIndex; i < markdown.length; i++) {
    const ch = markdown[i];
    if (/\s/.test(ch)) return;
    if (ch === '\\' && /[\\()]/.test(markdown[i + 1])) {
      i++;
    } else if (ch === '(') {
      depth++;
    } else if (ch === ')' && --depth === 0) {
      if (i === LINK_START.lastIndex) return;
      const url = markdown.slice(urlStart, i).replace(/\\([\\()])/g, '$1');
      return { label, url, end: i + 1 };
    }
  }
}

function* citationGroups(markdown: string) {
  const opening = /(\s*)\(\s*(?=\[)/g;
  const separator = /\s*(\)|[;,]\s*)/y;
  let match;
  while ((match = opening.exec(markdown))) {
    const links: Link[] = [];
    let link = readLink(markdown, opening.lastIndex);
    while (link) {
      links.push(link);
      separator.lastIndex = link.end;
      const next = separator.exec(markdown);
      if (!next) break;
      if (next[1] === ')') {
        opening.lastIndex = separator.lastIndex;
        // Only trim inline spacing. Line breaks can close a code fence,
        // and indentation can keep the citation inside a list item.
        const leading = match[1];
        const start = match.index + (/[\r\n]/.test(leading) ? leading.length : 0);
        yield { start, end: opening.lastIndex, links };
        break;
      }
      link = readLink(markdown, separator.lastIndex);
    }
  }
}

/** Identifies a page regardless of protocol, `www.`, fragment or trailing slash. */
export function sourceKey(url: string): string {
  try {
    const u = new URL(url);
    const host = u.hostname.replace(/^www\./, '').toLowerCase();
    return `${host}${u.pathname.replace(/\/+$/, '')}${u.search}`;
  } catch {
    return url;
  }
}

// For source discovery only, mask the label of each inline image. This
// leaves a linked thumbnail's outer [label](article) intact. Pair brackets
// first so that an unfinished image cannot hide the next real link.
function maskImageLabels(markdown: string): string {
  if (!markdown.includes('![')) return markdown;
  const chars = markdown.split('');
  const starts: number[] = [];
  // Skip escaped punctuation and code spans while looking for image labels.
  const tokens = /\\.|(`+)[^`]*\1|\r?\n[ \t]*\r?\n|!\[|\[|\]/g;
  let match;
  while ((match = tokens.exec(markdown))) {
    const token = match[0];
    if (token[0] === '\r' || token[0] === '\n') starts.length = 0;
    else if (token === '![') starts.push(match.index);
    else if (token === '[') starts.push(-1);
    else if (token === ']') {
      const start = starts.pop();
      if (start !== undefined && start >= 0 && markdown[tokens.lastIndex] === '(') {
        chars.fill(' ', start, tokens.lastIndex);
      }
    }
  }
  return chars.join('');
}

/** URLs the report cites, in the order they first appear. */
export function citedUrls(markdown: string): string[] {
  markdown = maskImageLabels(markdown);
  const seen = new Map<string, string>();
  for (let i = 0; i < markdown.length; i++) {
    if (markdown[i] !== '[') continue;
    const link = readLink(markdown, i);
    if (!link) continue;
    i = link.end - 1;
    const { url } = link;
    const key = sourceKey(url);
    if (!seen.has(key)) seen.set(key, url);
  }
  return Array.from(seen.values());
}

/** How often each source is cited inline, keyed by `sourceKey`. Links in the reference list do not count. */
export function citationCounts(markdown: string): Map<string, number> {
  const counts = new Map<string, number>();
  for (const { links } of citationGroups(markdown)) {
    for (const { url } of links) {
      const key = sourceKey(url);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  return counts;
}

/**
 * Turns the writer's inline citations, e.g. `([Diaz, 2026](https://...))`,
 * into numbered marks that point at the run's source list.
 */
export function numberCitations(markdown: string, numberFor: (url: string) => number | undefined): string {
  let result = '';
  let offset = 0;
  for (const { start, end, links } of citationGroups(markdown)) {
    const marks = links.map(({ label, url }) => {
      const n = numberFor(url);
      const safeLabel = label.replace(/"/g, '&quot;');
      const safeUrl = url.replace(/&/g, '&amp;').replace(/"/g, '&quot;');
      return `<a class="cite" href="${safeUrl}" data-cite="${n ?? ''}" data-label="${safeLabel}" aria-label="Source ${n ?? ''}: ${safeLabel}">${n ?? '•'}</a>`;
    });
    result += markdown.slice(offset, start) + `<sup class="cites">${marks.join('')}</sup>`;
    offset = end;
  }
  return result + markdown.slice(offset);
}
