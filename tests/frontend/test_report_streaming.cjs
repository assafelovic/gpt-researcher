// Run with: node --test tests/frontend/test_report_streaming.cjs
// Exercise the real frontend message handler and bundled Markdown parser offline.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const root = path.resolve(__dirname, '../..');
const showdown = require(path.join(root, 'frontend/vendor/js/showdown.min.js'));
const source = fs.readFileSync(path.join(root, 'frontend/scripts.js'), 'utf8');

function createClient(reportType) {
  const element = () => ({
    innerHTML: '', style: {}, value: 'Test research', scrollHeight: 0,
    classList: { add() {}, remove() {} },
    appendChild() {}, querySelectorAll: () => [],
    prepend(child) { this.notice = child.textContent; },
  });
  const elements = Object.fromEntries([
    'output', 'reportContainer', 'selectedImagesContainer', 'status',
    'reportActions', 'task', 'historyPanel', 'toast-notification',
    'submitButton', 'stopButton', 'maxSearchResults',
  ].map(id => [id, element()]));
  const sockets = [];
  const sanitized = [];
  const timers = [];
  const context = vm.createContext({
    window: {
      location: { protocol: 'http:', host: 'localhost:8000', pathname: '/' },
      addEventListener() {},
    },
    document: {
      getElementById: id => elements[id] || null,
      querySelector: selector => selector === 'select[name="report_type"]'
        ? { value: reportType } : selector.includes('[name=') ? { value: '' } : null,
      querySelectorAll: () => [],
      createElement: element,
    },
    WebSocket: class {
      static OPEN = 1;
      static CLOSED = 3;
      constructor() { this.readyState = 1; this.sent = []; sockets.push(this); }
      send(message) { this.sent.push(message); }
      close() { this.readyState = 3; }
    },
    // This spy verifies the existing sanitization boundary is retained;
    // DOMPurify's HTML filtering itself is not emulated by this DOM stub.
    DOMPurify: { sanitize(html) { sanitized.push(html); return html; } },
    showdown,
    console: { log() {}, debug() {}, warn() {}, error() {} },
    setTimeout(callback, delay) {
      const timer = { callback, delay };
      timers.push(timer);
      return timer;
    },
    clearTimeout(timer) {
      if (timers.includes(timer)) timers.splice(timers.indexOf(timer), 1);
    },
  });
  vm.runInContext(source, context);
  return {
    start() { vm.runInContext('GPTResearcher.startResearch()', context); },
    stop() { vm.runInContext('GPTResearcher.stopResearch()', context); },
    open() { sockets.at(-1).onopen({}); },
    drop() { sockets.at(-1).readyState = 3; sockets.at(-1).onclose({}); },
    reconnectScheduled() { return timers.some(({ delay }) => delay === 2000); },
    sockets,
    element: id => elements[id],
    send(type, output, content) {
      sockets.at(-1).onmessage({ data: JSON.stringify({ type, output, content }) });
    },
    finish() { this.send('path', { md: '/outputs/test.md' }); },
    reconnect() {
      sockets.at(-1).onclose({});
      const timer = timers.findIndex(({ delay }) => delay === 2000);
      assert.notEqual(timer, -1, 'a reconnect should be scheduled');
      timers.splice(timer, 1)[0].callback();
    },
    html() { return elements.reportContainer.innerHTML; },
    sanitized,
  };
}

const tableChunks = [
  '## Comparison\n\n| Method | Result |\n',
  '| --- | --- |\n',
  '| ACT | **Works** |\n',
  '| VLA | See [paper](https://example.com) |\n',
];

for (const reportType of ['research_report', 'deep', 'detailed_report']) {
  test(`${reportType}: table renders during streaming and survives completion`, () => {
    const client = createClient(reportType);
    client.start();
    for (const chunk of tableChunks) client.send('report', chunk);
    const html = client.html();
    assert.match(html, /<table>/);
    assert.equal((html.match(/<tr>/g) || []).length, 3);
    assert.match(html, /<strong>Works<\/strong>/);
    assert.match(html, /href="https:\/\/example.com"/);
    assert.equal(client.sanitized.at(-1), html);
    client.finish();
    assert.equal(client.html(), html);
  });

  test(`${reportType}: token-sized chunks preserve links and fenced code`, () => {
    const client = createClient(reportType);
    client.start();
    const markdown = '[paper](https://example.com)\n\n```python\nprint("ok")\n```\n';
    for (const character of markdown) client.send('report', character);
    assert.match(client.html(), /<a [^>]*href="https:\/\/example.com"/);
    assert.match(client.html(), /<pre><code[^>]*>[\s\S]*print/);
    assert.equal((client.html().match(/<pre>/g) || []).length, 1);
    client.finish();
    assert.match(client.html(), /<pre><code/);
  });

  test(`${reportType}: a new research run does not retain previous content`, () => {
    const client = createClient(reportType);
    client.start();
    for (const chunk of tableChunks) client.send('report', chunk);
    client.finish();
    client.start();
    assert.equal(client.html(), '');
    client.send('report', 'A fresh ');
    client.send('report', 'paragraph.');
    assert.equal(client.html(), '<p>A fresh paragraph.</p>');
    client.finish();
    assert.equal(client.html(), '<p>A fresh paragraph.</p>');
  });

  test(`${reportType}: a table split across connections retains its header`, () => {
    const client = createClient(reportType);
    client.start();
    client.send('report', tableChunks[0]);
    client.reconnect();
    for (const chunk of tableChunks.slice(1)) client.send('report', chunk);
    assert.match(client.html(), /<table>/);
    assert.match(client.html(), /<th[^>]*>Method<\/th>/);
    assert.equal((client.html().match(/<tr>/g) || []).length, 3);
    const html = client.html();
    client.finish();
    assert.equal(client.html(), html);
  });

  test(`${reportType}: starting over before completion clears partial Markdown`, () => {
    const client = createClient(reportType);
    client.start();
    client.send('report', '```python\nunfinished');
    client.start();
    client.send('report', 'New report.');
    assert.equal(client.html(), '<p>New report.</p>');
  });
}

function assertReadyForNewRun(client, status) {
  assert.equal(client.element('status').innerHTML, status);
  assert.equal(client.element('reportActions').style.display, 'block');
  assert.equal(client.element('submitButton').disabled, false);
  assert.equal(client.element('stopButton').style.display, 'none');
}

test('Stop is offered only while a run is active', () => {
  const client = createClient('research_report');
  client.start();
  assert.equal(client.element('submitButton').disabled, true);
  assert.equal(client.element('stopButton').style.display, 'block');
  client.send('logs', 'Scraping', 'scraping_urls');
  assert.equal(client.element('submitButton').disabled, true);
  client.finish();
  assert.equal(client.element('submitButton').disabled, false);
  assert.equal(client.element('stopButton').style.display, 'none');
});

test('Stop asks the server and marks a partial report as incomplete', () => {
  const client = createClient('research_report');
  client.start();
  client.open();
  client.send('report', '# Half');
  client.stop();
  assert.equal(client.sockets[0].sent.at(-1), 'stop');
  assert.equal(client.element('stopButton').textContent, 'Stopping...');
  client.send('logs', 'Research stopped.', 'stopped');
  assertReadyForNewRun(client, 'Research stopped.');
  assert.match(client.element('reportContainer').notice, /incomplete/);
  client.start();
  client.open();
  assert.match(client.sockets[1].sent[0], /^start /);
});

test('a second click, or a dropped connection, still ends a stopping run', () => {
  for (const finish of ['stop', 'drop']) {
    const client = createClient('research_report');
    client.start();
    client.stop();
    client[finish]();
    assert.equal(client.sockets[0].readyState, 3);
    assertReadyForNewRun(client, 'Research stopped.');
    assert.equal(client.reconnectScheduled(), false);
  }
});

test('Stop during a reconnect cancels it, so no new run is started', () => {
  const client = createClient('research_report');
  client.start();
  client.drop();
  assert.equal(client.reconnectScheduled(), true);
  client.stop();
  assertReadyForNewRun(client, 'Research stopped.');
  assert.equal(client.reconnectScheduled(), false);
});

test('a reconnection never sends the start command twice', () => {
  const client = createClient('research_report');
  client.start();
  client.open();
  client.reconnect();
  client.finish();
  client.open();
  assert.deepEqual(client.sockets.map(socket => socket.sent.length), [1, 0]);
});

test('a failed run ends, and its error text is sanitized', () => {
  for (const type of ['logs', 'error']) {
    const client = createClient('research_report');
    client.start();
    client.send(type, 'Error: <img src=x onerror=alert(1)>', 'error');
    assertReadyForNewRun(client, 'Research failed!');
    assert.equal(client.sanitized.at(-1), 'Error: <img src=x onerror=alert(1)>');
  }
});

test('a late stop reply does not change a finished run', () => {
  const client = createClient('research_report');
  client.start();
  client.finish();
  const rendered = client.sanitized.length;
  client.send('logs', 'No research is running.', 'stopped');
  assert.equal(client.sanitized.length, rendered);
  assert.equal(client.element('status').innerHTML, 'Research finished!');
});
