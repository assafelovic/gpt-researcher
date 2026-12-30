// Run with Node 22.18+ using node --test tests/frontend/test_run_sources.mjs
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { test } from 'node:test';

// The Next.js bundler resolves the extensionless import in run.ts; Node needs the file name.
const hooks = registerHooks({
  resolve: (specifier, context, next) => next(specifier === './citations' ? './citations.ts' : specifier, context),
});
const { reduceRun } = await import('../../frontend/nextjs/lib/research/run.ts');
hooks.deregister();

const sourcesOf = (...urls) =>
  reduceRun(
    'Example',
    urls.map((metadata, t) => ({ type: 'logs', content: 'added_source_url', output: 'Added source url to research', metadata, t })),
  ).sources.map(({ domain, path }) => ({ domain, path }));

test('readable paths are decoded', () => {
  assert.deepEqual(sourcesOf('https://www.example.org/caf%C3%A9/?q=a%20b', 'https://example.org/'), [
    { domain: 'example.org', path: '/café/?q=a b' },
    { domain: 'example.org', path: '' },
  ]);
});

test('a page keeps its domain when its path is not valid UTF-8', () => {
  // "日本" in EUC-JP, "Россия" in Windows-1251 and a percent sign that starts no escape.
  assert.deepEqual(
    sourcesOf('https://www.example.jp/wiki/?%C6%FC%CB%DC', 'https://example.ru/%D0%EE%F1%F1%E8%FF/', 'https://example.org/100%-cotton'),
    [
      { domain: 'example.jp', path: '/wiki/?%C6%FC%CB%DC' },
      { domain: 'example.ru', path: '/%D0%EE%F1%F1%E8%FF' },
      { domain: 'example.org', path: '/100%-cotton' },
    ],
  );
});

test('a local document is still listed by its name', () => {
  assert.deepEqual(sourcesOf('reports/annual.pdf'), [{ domain: 'reports/annual.pdf', path: '' }]);
});
