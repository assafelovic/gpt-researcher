// Run with Node 22.18+ using node --test tests/frontend/test_ime_enter.mjs
// Typing Japanese, Chinese or Korean, people press Enter to confirm a word.
// That Enter must not send the message they are still writing.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import vm from 'node:vm';
import { isComposingKey } from '../../frontend/nextjs/lib/keyboard.ts';

const showdown = createRequire(import.meta.url)('../../frontend/vendor/js/showdown.min.js');

const SENDS = { key: 'Enter', keyCode: 13, isComposing: false };
// The Enter that confirms a word, as macOS browsers report it.
const CONFIRMS = {
  Chrome: { key: 'Enter', keyCode: 229, isComposing: true },
  // Safari ends the composition first, so isComposing is already false.
  Safari: { key: 'Enter', keyCode: 229, isComposing: false },
};

const reactEvent = ({ isComposing, ...rest }) => ({ ...rest, nativeEvent: { isComposing } });

test('the Next.js inputs tell a confirming Enter from a sending one', () => {
  assert.equal(isComposingKey(reactEvent(SENDS)), false);
  for (const [browser, event] of Object.entries(CONFIRMS)) {
    assert.equal(isComposingKey(reactEvent(event)), true, browser);
  }
  // isComposing is enough on its own, whatever the key code says.
  assert.equal(isComposingKey(reactEvent({ ...SENDS, isComposing: true })), true);
});

function openStaticChat(draft) {
  const element = () => ({
    innerHTML: '', style: {}, children: [], listeners: {},
    classList: { add() {}, remove() {} },
    appendChild(child) { this.children.push(child); },
    addEventListener(type, listener) { this.listeners[type] = listener; },
    setAttribute() {}, remove() {}, querySelector: () => null, querySelectorAll: () => [],
  });
  const elements = { chatInput: element(), sendChatBtn: element(), chatMessages: element() };
  elements.chatInput.value = draft;
  const context = vm.createContext({
    window: { location: {}, addEventListener() {} },
    document: {
      getElementById: id => elements[id] || null,
      querySelector: () => null, querySelectorAll: () => [],
      createElement: element, addEventListener() {}, body: element(),
    },
    WebSocket: class { static OPEN = 1; send() {} },
    DOMPurify: { sanitize: html => html },
    showdown,
    console: { log() {}, debug() {}, warn() {}, error() {} },
    setTimeout() {}, clearTimeout() {},
  });
  const source = fs.readFileSync(new URL('../../frontend/scripts.js', import.meta.url), 'utf8');
  vm.runInContext(`${source}\nGPTResearcher.initChat();`, context);
  return {
    input: elements.chatInput,
    sent: () => elements.chatMessages.children.some(({ className }) => className.includes('user-message')),
    press(event) {
      let prevented = false;
      elements.chatInput.listeners.keydown({ ...event, preventDefault() { prevented = true; } });
      return prevented;
    },
  };
}

for (const [browser, event] of Object.entries(CONFIRMS)) {
  test(`the static chat keeps the draft when Enter confirms a word in ${browser}`, () => {
    const chat = openStaticChat('にほんご');
    assert.equal(chat.press(event), false, 'the input method needs this key');
    assert.equal(chat.sent(), false);
    assert.equal(chat.input.value, 'にほんご');
  });
}

test('the static chat still sends on a plain Enter', () => {
  const chat = openStaticChat('日本語');
  assert.equal(chat.press(SENDS), true);
  assert.equal(chat.sent(), true);
  assert.equal(chat.input.value, '');
});
