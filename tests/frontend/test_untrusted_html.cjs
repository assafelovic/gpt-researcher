// Run with: node --test tests/frontend/test_untrusted_html.cjs
// Chat replies and saved history are untrusted; both must reach the DOM only
// through DOMPurify. The stub marks whatever it was asked to sanitize. :-)
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const root = path.resolve(__dirname, '../..');
const showdown = require(path.join(root, 'frontend/vendor/js/showdown.min.js'));
const source = fs.readFileSync(path.join(root, 'frontend/scripts.js'), 'utf8');
const HOSTILE = '<img src=x onerror="alert(1)">';

function escapingElement() {
  return {
    innerHTML: '', style: {}, children: [], scrollHeight: 0,
    classList: { add() {}, remove() {} },
    set textContent(text) {
      this.innerHTML = String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    },
    appendChild(child) { this.children.push(child); },
    setAttribute() {}, addEventListener() {},
    querySelector: () => null, querySelectorAll: () => [],
  };
}

function loadPage(history = []) {
  const elements = {
    chatMessages: escapingElement(),
    historyEntries: escapingElement(),
  };
  const context = vm.createContext({
    window: { location: {}, addEventListener() {} },
    document: {
      get cookie() {
        return `testcookie=1; conversationHistory=${encodeURIComponent(JSON.stringify(history))}`;
      },
      set cookie(value) {},
      getElementById: id => elements[id] || null,
      querySelector: () => null, querySelectorAll: () => [],
      createElement: escapingElement, addEventListener() {},
      body: escapingElement(),
    },
    DOMPurify: { sanitize: html => `[sanitized]${html}` },
    showdown,
    console: { log() {}, debug() {}, warn() {}, error() {} },
    setTimeout() {}, clearTimeout() {}, setInterval() {},
  });
  vm.runInContext(source, context);
  return { elements, run: code => vm.runInContext(code, context) };
}

test('assistant replies are sanitized after Markdown conversion', () => {
  const page = loadPage();
  page.run(`GPTResearcher.addChatMessage(${JSON.stringify(`**hi** ${HOSTILE}`)}, false)`);
  const [message] = page.elements.chatMessages.children;
  assert.match(message.innerHTML, /^\[sanitized\]/);
  assert.match(message.innerHTML, /<strong>hi<\/strong>/);
});

test('user messages are escaped', () => {
  const page = loadPage();
  page.run(`GPTResearcher.addChatMessage(${JSON.stringify(HOSTILE)}, true)`);
  assert.doesNotMatch(page.elements.chatMessages.children[0].innerHTML, /<img/);
});

test('history entries escape the prompt and link attributes', () => {
  const page = loadPage([
    { prompt: HOSTILE, links: { pdf: '"><img src=x onerror=alert(1)>' }, timestamp: '2026-01-01' },
  ]);
  try { page.run('GPTResearcher.init()'); } catch { /* the rest of the page is not stubbed */ }
  const [entry] = page.elements.historyEntries.children;
  assert.match(entry.innerHTML, /^\[sanitized\]/);
  assert.doesNotMatch(entry.innerHTML, /<img/);
  assert.match(entry.innerHTML, /href="&quot;&gt;/);
});
