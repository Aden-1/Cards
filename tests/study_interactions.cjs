// Runs the rendered Study script against a small event-propagating DOM fixture.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tagName = 'DIV', parent = null) {
    this.tagName = tagName;
    this.parent = parent;
    this.listeners = new Map();
    this.attributes = new Map();
    this.classList = { toggle: () => {} };
    this.style = {};
    this.children = [];
    this.textContent = '';
    this.innerHTML = '';
    this.disabled = false;
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  querySelector() { return this.children[0]; }
  focus() {}
  replaceChildren(...children) { this.children = children; }

  appendChild(child) {
    child.parent = this;
    this.children.push(child);
  }

  setAttribute(name, value) { this.attributes.set(name, String(value)); }

  closest(selector) {
    const parts = selector.split(',').map((part) => part.trim());
    for (let node = this; node instanceof Element; node = node.parent) {
      if (parts.some((part) => {
        if (part === '[contenteditable]') return node.attributes.has('contenteditable');
        if (part === '[tabindex]') return node.attributes.has('tabindex');
        if (part.startsWith('[role=')) return part.includes(node.attributes.get('role')) && node.attributes.has('role');
        if (part === 'a[href]') return node.tagName === 'A' && node.attributes.has('href');
        return node.tagName.toLowerCase() === part;
      })) return node;
    }
    return null;
  }
}

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const document = {
  listeners: new Map(),
  addEventListener: Element.prototype.addEventListener,
  createElement: (name) => new Element(name.toUpperCase()),
  getElementById: (id) => elements.get(id) || null,
};
const elements = new Map();
for (const id of [
  'speedControls', 'speedStart', 'speedClock', 'speedScore',
  'practiceMode', 'practiceOptions', 'practiceStatus', 'retryMissed',
  'recallPanel', 'recallAnswer', 'recallResult', 'checkRecall', 'reverseCards', 'shuffleCards', 'starredOnly', 'totalCards', 'studySection', 'currentCardNumber', 'progressBar',
  'progressText', 'cardQuestion', 'answerInteractiveCard',
  'answerCardContent', 'prevBtn', 'revealAnswerBtn', 'nextBtn',
]) elements.set(id, new Element('DIV', document));
elements.get('answerInteractiveCard').setAttribute('role', 'button');
elements.get('answerInteractiveCard').setAttribute('tabindex', '0');

function fire(target, type, properties = {}) {
  const event = {
    type, target, key: '', defaultPrevented: false, propagationStopped: false,
    isComposing: false, repeat: false, altKey: false, ctrlKey: false,
    metaKey: false, shiftKey: false, keyCode: 0, ...properties,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.propagationStopped = true; },
  };
  for (let node = target; node; node = node.parent) {
    event.currentTarget = node;
    for (const listener of node.listeners.get(type) || []) listener(event);
    if (event.propagationStopped) break;
  }
  return event;
}

const localStorage = new Map();
localStorage.getItem = localStorage.get;
localStorage.setItem = localStorage.set;
const context = vm.createContext({ document, Element, window: {}, console, localStorage });
vm.runInContext(input.script, context);
assert.equal(elements.get('cardQuestion').textContent, '', 'must wait for shared renderer');
context.window.cardsApp = {
  renderRichText: (element, value) => { element.textContent = value; },
};
// Simulate a touch screen for the single-card run and a mouse for the multi-card run.
context.window.matchMedia = query => ({ matches: query === '(pointer: coarse)' && input.single });
fire(document, 'DOMContentLoaded');
assert.equal(elements.get('answerCardContent').children[0].textContent,
  input.single ? 'Tap to show the answer' : 'Click to show the answer');
assert.equal(elements.get('cardQuestion').textContent, input.single ? 'Only question' : 'Question A');
assert.equal(elements.get('nextBtn').textContent, input.single ? 'Start again' : 'Next card');
if (input.single) {
  fire(elements.get('answerInteractiveCard'), 'click');
  assert.equal(vm.runInContext('isAnswerVisible', context), true);
  fire(elements.get('nextBtn'), 'click');
  assert.equal(elements.get('cardQuestion').textContent, 'Only question');
  assert.equal(vm.runInContext('isAnswerVisible', context), false);
  console.log('Study script interaction checks passed');
  process.exit(0);
}

const body = new Element('BODY', document);
const search = new Element('INPUT', document);
for (const key of ['d', ' ', 'a', 'ArrowLeft', 'ArrowRight']) {
  assert.equal(fire(search, 'keydown', { key }).defaultPrevented, false, `search ${key}`);
}
assert.equal(elements.get('cardQuestion').textContent, 'Question A');

for (const properties of [
  { defaultPrevented: true }, { isComposing: true }, { keyCode: 229 },
  { key: 'Process' },
  { shiftKey: true }, { ctrlKey: true }, { altKey: true },
  { metaKey: true }, { repeat: true },
]) {
  fire(body, 'keydown', { key: 'd', ...properties });
  assert.equal(elements.get('cardQuestion').textContent, 'Question A');
}
const editor = new Element('SPAN', document);
editor.setAttribute('contenteditable', 'true');
assert.equal(fire(editor, 'keydown', { key: 'd' }).defaultPrevented, false);
const nativeButton = new Element('BUTTON', document);
assert.equal(fire(nativeButton, 'keydown', { key: 'd' }).defaultPrevented, false);

assert.equal(fire(body, 'keydown', { key: 'd' }).defaultPrevented, true);
assert.equal(elements.get('cardQuestion').textContent, 'Question B');
assert.equal(elements.get('nextBtn').textContent, 'Start again');
assert.equal(fire(body, 'keydown', { key: 'a' }).defaultPrevented, true);
assert.equal(elements.get('cardQuestion').textContent, 'Question A');

const answer = elements.get('answerInteractiveCard');
assert.equal(fire(answer, 'keydown', { key: ' ' }).defaultPrevented, true);
assert.equal(vm.runInContext('isAnswerVisible', context), true, 'Space toggles once');
assert.equal(fire(answer, 'keydown', { key: 'Enter' }).defaultPrevented, true);
assert.equal(vm.runInContext('isAnswerVisible', context), false, 'Enter toggles once');
fire(answer, 'click');
assert.equal(vm.runInContext('isAnswerVisible', context), true, 'pointer toggles once');
// Both ways of revealing an answer must expose the same state.
assert.equal(answer.attributes.get('aria-expanded'), 'true');
assert.equal(elements.get('revealAnswerBtn').textContent, 'Hide answer');
fire(elements.get('revealAnswerBtn'), 'click');
assert.equal(elements.get('revealAnswerBtn').attributes.get('aria-expanded'), 'false');
assert.equal(elements.get('revealAnswerBtn').textContent, 'Show answer');
assert.equal(vm.runInContext('isAnswerVisible', context), false);

fire(elements.get('nextBtn'), 'click');
assert.equal(elements.get('cardQuestion').textContent, 'Question B');
fire(elements.get('nextBtn'), 'click');
assert.equal(elements.get('cardQuestion').textContent, 'Question A', 'restart');
console.log('Study script interaction checks passed');

 // The filter should show just the marked card and preserve it on return.
vm.runInContext('allCards[1].starred = true', context);
const filter = elements.get('starredOnly');
filter.checked = true;
fire(filter, 'change');
assert.equal(elements.get('totalCards').textContent, 1);
assert.equal(elements.get('cardQuestion').textContent, 'Question B');
filter.checked = false;
fire(filter, 'change');
assert.equal(elements.get('totalCards').textContent, 2);

// Fix the random draw so the two-card shuffle deterministically swaps them.
vm.runInContext('Math.random = () => 0', context);
const shuffle = elements.get('shuffleCards');
shuffle.checked = true;
fire(shuffle, 'change');
assert.equal(vm.runInContext('currentCards[0].question', context), 'Question B');
shuffle.checked = false;
fire(shuffle, 'change');
assert.equal(vm.runInContext('currentCards[0].question', context), 'Question A');

// Reverse must accept the original prompt and reset the reveal state.
const reverse = elements.get('reverseCards');
reverse.checked = true;
fire(reverse, 'change');
assert.equal(elements.get('cardQuestion').textContent, 'Answer B');
assert.equal(vm.runInContext('studySides(currentCards[currentCardIndex]).answers[0]', context), 'Question B');
reverse.checked = false;
fire(reverse, 'change');
assert.equal(elements.get('cardQuestion').textContent, 'Question B');

// Reopening a session restores the card by ID, without storing its text.
vm.runInContext('savePosition(); currentCardIndex = 0; resumePosition()', context);
assert.equal(vm.runInContext('currentCardIndex', context), 1);
assert.ok(!JSON.stringify([...localStorage.values()]).includes('Question B'));

// Practice accepts casing and spacing changes but preserves numeric punctuation.
const mode = elements.get('practiceMode');
mode.value = 'typed';
fire(mode, 'change');
assert.equal(elements.get('recallPanel').hidden, false);
elements.get('recallAnswer').value = '  ANSWER   b ';
fire(elements.get('checkRecall'), 'click');
assert.equal(elements.get('recallResult').textContent, 'Correct!');
elements.get('recallAnswer').value = 'Other';
fire(elements.get('recallAnswer'), 'keydown', {key: 'Enter'});
assert.match(elements.get('recallResult').textContent, /Try again/);
assert.notEqual(vm.runInContext("normalAnswer('-1.5')", context), '15');

// A miss creates a retry pass and a successful retry clears it.
mode.value = 'choice';
fire(mode, 'change');
const options = elements.get('practiceOptions');
assert.equal(options.children.length, 2);
fire(options.children.find(button => button.textContent === 'Answer A'), 'click');
const retry = elements.get('retryMissed');
assert.equal(retry.hidden, false);
fire(retry, 'click');
assert.equal(elements.get('totalCards').textContent, 1);
fire(options.children.find(button => button.textContent === 'Answer B'), 'click');
fire(retry, 'click');
assert.equal(retry.hidden, true);
assert.equal(elements.get('totalCards').textContent, 2);
mode.value = 'truefalse';
fire(mode, 'change');
assert.equal(options.children[1].textContent, 'True');
assert.equal(options.children[2].textContent, 'False');
fire(options.children[options.children[0].textContent.endsWith('Answer B') ? 1 : 2], 'click');
assert.match(elements.get('practiceStatus').textContent, /Correct!/);

// Simulate the deadline without waiting a minute or relying on the timer callback.
context.setInterval = () => 1;
context.clearInterval = () => {};
mode.value = 'speed';
fire(mode, 'change');
fire(elements.get('speedStart'), 'click');
fire(options.children.find(button => button.textContent === 'Answer B'), 'click');
assert.match(elements.get('speedScore').textContent, /1 \/ 1/);
assert.equal(elements.get('cardQuestion').textContent, 'Question A');
vm.runInContext('speedDeadline = Date.now() - 1', context);
fire(options.children[0], 'click');
assert.match(elements.get('speedScore').textContent, /Time up! 1 \/ 1/);
assert.equal(options.hidden, true);
