import assert from 'node:assert/strict';
import { test } from 'node:test';
import { citationCounts, citedUrls, numberCitations, sourceKey } from './citations.ts';

const balanced = 'https://example.org/Mercury_(planet)';
const unmatchedOpening = 'https://example.org/(scan';
const unmatchedClosing = 'https://example.org/scan)';
const outOfOrder = 'https://example.org/scan)(12';

test('source discovery skips embedded images but keeps article links in order', () => {
  const image = 'https://example.org/figure.png';
  const article = 'https://example.org/article';
  const report = `![Figure](${image}) See ([Study](${article})). ![Map](<${unmatchedClosing}>)`;

  assert.deepEqual(citedUrls(report), [article]);
  assert.deepEqual(citedUrls(`![Figure](${image}) [Source](${image})`), [image]);
});

test('a linked thumbnail cites the article, not the embedded image', () => {
  const page = 'https://example.org/page';
  const report = `[![Chart](<${unmatchedClosing}>)](${page})`;
  assert.deepEqual(citedUrls(report), [page]);
  assert.deepEqual(citedUrls(`[![](${balanced})](${page})`), [page]);
});

test('a literal image opener cannot hide a later article', () => {
  const report = 'Write `![` to start an image.\n\nSee ([Study](' + balanced + ')).';
  assert.deepEqual(citedUrls(report), [balanced]);
  const paragraphs = 'An unfinished ![ label.\n\nSee [Study](' + balanced + '). End with ](path).';
  assert.deepEqual(citedUrls(paragraphs), [balanced]);
});

test('a link in image alt text is not a source, but a link around a local chart is', () => {
  const chart = '![Chart [credit](https://example.org/credit)](https://example.org/chart.png)';
  const thumbnail = `[![Result](/outputs/images/result.png)](${balanced})`;
  assert.deepEqual(citedUrls(`${chart} ${thumbnail}`), [balanced]);
});

test('image syntax in code leaves the surrounding article link intact', () => {
  const report = '([What does `![` mean?](' + balanced + ')).';
  assert.deepEqual(citedUrls(report), [balanced]);
  const example = 'Start with `![`. See ' + report + ' Then enter `](path)`.';
  assert.deepEqual(citedUrls(example), [balanced]);
});

test('a link inside a bracketed sentence keeps its own destination', () => {
  const report = `[Compare ([Study](${balanced})).](https://example.org/collection)`;
  assert.deepEqual(citedUrls(report), [balanced]);
});

test('an escaped exclamation mark before a link is literal text', () => {
  assert.deepEqual(citedUrls(String.raw`\![Study](${balanced})`), [balanced]);
  assert.deepEqual(citedUrls(String.raw`\\![Figure](${balanced})`), []);
});

test('source discovery keeps balanced and angle-bracketed destinations in order', () => {
  const report = [
    `[Mercury](${balanced})`,
    `[Open](<${unmatchedOpening}>)`,
    `[Close](<${unmatchedClosing}>)`,
    `[Out of order](<${outOfOrder}>)`,
    `[Repeated](<${unmatchedClosing}#details>)`,
  ].join('\n');
  assert.deepEqual(citedUrls(report), [balanced, unmatchedOpening, unmatchedClosing, outOfOrder]);
});

test('inline citation groups use the same destinations for counting and numbering', () => {
  const report = `See ([Mercury](${balanced}); [Open](<${unmatchedOpening}>), [Close](<${unmatchedClosing}>)).\n\n- [Reference](<${unmatchedClosing}>)`;
  const urls = [balanced, unmatchedOpening, unmatchedClosing];
  assert.deepEqual(citationCounts(report), new Map(urls.map((url) => [sourceKey(url), 1])));
  const numbered = numberCitations(report, (url) => urls.indexOf(url) + 1);
  urls.forEach((url, index) => assert.ok(numbered.includes(`href="${url}" data-cite="${index + 1}"`)));
  assert.ok(numbered.endsWith(`- [Reference](<${unmatchedClosing}>)`));
});

test('an incomplete angle-bracketed link does not hide the next valid link', () => {
  const report = `[Incomplete](<https://example.org/missing>\n[Mercury](${balanced})`;
  assert.deepEqual(citedUrls(report), [balanced]);
});
