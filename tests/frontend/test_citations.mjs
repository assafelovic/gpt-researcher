// Run with Node 22.18+ using node --test tests/frontend/test_citations.mjs
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { citationCounts, citedUrls, numberCitations, sourceKey } from '../../frontend/nextjs/lib/research/citations.ts';

test('a parenthesized page title keeps its source number and closing punctuation', () => {
  const url = 'https://en.wikipedia.org/wiki/Mercury_(planet)';
  const report = `See ([NASA (2025)](${url})).\n\n- [Mercury](${url})`;

  assert.deepEqual(citedUrls(report), [url]);
  assert.equal(citationCounts(report).get(sourceKey(url)), 1);
  const html = numberCitations(report, (link) => (link === url ? 4 : undefined));
  assert.ok(html.includes(`href="${url}" data-cite="4" data-label="NASA (2025)"`));
  assert.ok(html.endsWith(`>4</a></sup>.\n\n- [Mercury](${url})`));
});

test('grouped citations keep nested destinations separate from ordinary links', () => {
  const first = 'https://example.org/a(b(c))d';
  const second = 'https://example.net/p';
  const report = `([A](${first}); [B](${second})), ([A](${first}))`;

  assert.deepEqual(citedUrls(report), [first, second]);
  assert.deepEqual([...citationCounts(report)], [[sourceKey(first), 2], [sourceKey(second), 1]]);
  const html = numberCitations(report, (url) => (url === first ? 1 : 2));
  assert.deepEqual([...html.matchAll(/data-cite="(\d+)"/g)].map((m) => m[1]), ['1', '2', '1']);
  assert.ok(html.includes('</sup>,<sup class="cites">'));
});

test('escaped parentheses are literal parts of the destination', () => {
  const report = String.raw`([A](https://example.org/a\)b), [B](https://example.org/a\(b))`;
  assert.deepEqual(citedUrls(report), ['https://example.org/a)b', 'https://example.org/a(b']);
  assert.equal(citationCounts(report).size, 2);
});

test('a citation after a code fence starts on its own line', () => {
  const example = '```python\r\nprint(1)\r\n```\r\n\r\n';
  const next = '\r\n\r\n## Findings';
  const report = `${example}([Study](https://example.org/paper))${next}`;

  const html = numberCitations(report, () => 1);
  assert.ok(html.startsWith(`${example}<sup class="cites">`));
  assert.ok(html.endsWith(`</sup>${next}`));
});

test('a citation in a second list paragraph keeps its indentation', () => {
  const report = '- Evidence\n\n  ([Study](https://example.org/paper))';
  assert.ok(numberCitations(report, () => 1).startsWith('- Evidence\n\n  <sup class="cites">'));
});

test('a citation at the start of a list item or heading keeps the marker spacing', () => {
  const citation = '([Study](https://example.org/paper))';
  for (const prefix of ['- ', '* ', '+ ', '1. ', '2) ', '  - ', '- [x] ', '> - ', '# ', 'Intro\r\n## ']) {
    const html = numberCitations(prefix + citation, () => 1);
    assert.ok(html.startsWith(prefix + '<sup class="cites">'), prefix);
  }
  const inline = numberCitations('- Claim ' + citation, () => 1);
  assert.ok(inline.startsWith('- Claim<sup class="cites">'));
});

test('an unfinished link is left alone while the report is streaming', () => {
  const partial = 'See ([A](https://example.org/a(b)';
  assert.deepEqual(citedUrls(partial), []);
  assert.equal(citationCounts(partial).size, 0);
  assert.equal(numberCitations(partial, () => 1), partial);
});
