import assert from 'node:assert/strict';
import { test } from 'node:test';
import { registerHooks } from 'node:module';

// Resolve the frontend's local extensionless imports as Next.js does.
const loader = registerHooks({
  resolve(specifier, context, nextResolve) {
    if (context.parentURL?.includes('/frontend/nextjs/lib/research/') && /^\.\/[a-z]+$/.test(specifier)) {
      return nextResolve(`${specifier}.ts`, context);
    }
    return nextResolve(specifier, context);
  },
});
const { summarize } = await import('../../frontend/nextjs/lib/research/reports.ts');
loader.deregister();

const archiveTitle = (answer) => summarize({ id: 'fixture', question: 'How do I configure this tool?', answer, timestamp: 1800000000000 }).title;

test('an archive title ignores comments in a fenced code example', () => {
  const example = 'Example shell setup:\n\n```sh\n# Install dependencies\nprintf "ready\\n"\n```\n\nThe output confirms it is ready.';
  assert.equal(archiveTitle(example), 'How do I configure this tool?');
});

test('an actual heading following a code fence becomes the title', () => {
  const answer = '~~~python\n# Example only\nprint("ready")\n~~~\n\n# Configuration guide\n\nSummary.';
  assert.equal(archiveTitle(answer), 'Configuration guide');
});

test('shorter or mismatched fence markers inside a block do not end it', () => {
  const answer = '````text\n```\n# Still code\n~~~\n# Also code\n````\n\n# Actual heading';
  assert.equal(archiveTitle(answer), 'Actual heading');
});

test('an unfinished code block does not provide a report title', () => {
  assert.equal(archiveTitle('```sh\n# Sample only\n'), 'How do I configure this tool?');
});

test('normal report heading and query fallback remain unchanged', () => {
  assert.equal(archiveTitle('# Real report\n\nDetails.'), 'Real report');
  assert.equal(archiveTitle('## Section\n\nDetails.'), 'How do I configure this tool?');
});

test('an indented CRLF fence only closes on a marker with no trailing text', () => {
  const answer = '   ```sh\r\n# Code\r\n   ```not a closing fence\r\n# Still code\r\n   ```` \t\r\n\r\n# Real title';
  assert.equal(archiveTitle(answer), 'Real title');
});
