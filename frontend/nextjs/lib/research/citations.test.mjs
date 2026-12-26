import assert from 'node:assert/strict';
import { test } from 'node:test';
import { citationCounts, citedUrls, numberCitations, sourceKey } from './citations.ts';

const balanced = 'https://example.org/Mercury_(planet)';
const unmatchedOpening = 'https://example.org/(scan';
const unmatchedClosing = 'https://example.org/scan)';
const outOfOrder = 'https://example.org/scan)(12';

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
