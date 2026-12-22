// Runs the rendered Match script against a small DOM fixture and checks round dealing.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(tagName = 'DIV', parent = null) {
    this.tagName = tagName;
    this.parent = parent;
    this.listeners = new Map();
    this.attributes = new Map();
    this.dataset = {};
    this.style = {};
    this.children = [];
    this.textContent = '';
    this.innerHTML = '';
    this.hidden = false;
  }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
  closest() { return null; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
}

const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = new Map();
for (const id of [
  'matchInstruction', 'questionStack', 'answerStack', 'questionsRemaining', 'answersRemaining',
  'gameGridContainer', 'completionMessage', 'matchTimerShell', 'matchTimerRingProgress',
  'matchTimerValue', 'shuffleMatchBtn',
]) elements.set(id, new Element('DIV'));

const document = {
  listeners: new Map(),
  activeElement: { closest: () => null },
  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  },
  getElementById: (id) => elements.get(id) || null,
  querySelectorAll: () => [],
};
const window = {
  innerHeight: 800,
  cardsCsrfToken: 'test-token',
  matchMedia: (query) => ({ matches: query === '(max-width: 960px)' }),
  cardsApp: {
    enhanceRichText() {},
    showError() {},
    clearError() {},
    showToast() {},
  },
};
const context = vm.createContext({ document, Element, window, console, Math, Date });


// Use a small deterministic PRNG so the round checks are reproducible.
vm.runInContext(`
  let __seed = 7;
  Math.random = () => {
    __seed = (__seed * 16807) % 2147483647;
    return __seed / 2147483647;
  };
`, context);

// Run the ready handler body directly so the harness can inspect its local round state.
const body = input.script.slice(input.script.indexOf('{') + 1, input.script.lastIndexOf('}'));
vm.runInContext(body, context);

const activeQ = () => vm.runInContext('activeQuestionIds.slice()', context);
const pendingQ = () => vm.runInContext('pendingQuestionIds.slice()', context);
const activeA = () => vm.runInContext('activeAnswerIds.slice()', context);
const answersFor = (questionId) => vm.runInContext(
  `questionMap.get(${questionId}).answer_objects.map((answer) => answer.answer_id)`, context);
const solve = (questionId) => {
  const answerId = answersFor(questionId)[0];
  vm.runInContext(`handleMatch(${answerId}, ${questionId})`, context);
  return answerId;
};

assert.equal(activeQ().length, 4, 'first compact round should deal four pairs');
assert.equal(pendingQ().length, 2, 'remaining pairs stay pending until the round is solved');
assert.equal(activeA().length, 4, 'answers are dealt for the active round only');
assert.deepEqual(new Set(activeA()), new Set(activeQ().flatMap(answersFor)));

const firstQuestion = activeQ()[0];
const firstAnswer = solve(firstQuestion);
assert.equal(activeQ().length, 3, 'solving one pair must not replace it immediately');
assert.equal(pendingQ().length, 2, 'pending pairs are not consumed mid-round');
assert.equal(activeA().length, 3, 'only the matched answer leaves the board');
assert.equal(vm.runInContext(`completedQuestionIds.has(${firstQuestion})`, context), true);
assert.equal(vm.runInContext(`matchedAnswerIds.has(${firstAnswer})`, context), true);
for (const pendingId of pendingQ()) {
  assert.ok(!activeQ().includes(pendingId), 'pending questions wait for a fresh round');
  for (const answerId of answersFor(pendingId)) {
    assert.ok(!activeA().includes(answerId), 'pending answers wait for a fresh round');
  }
}

while (activeQ().length > 1) solve(activeQ()[0]);
const lastQuestion = activeQ()[0];
const lastAnswer = solve(lastQuestion);
assert.equal(vm.runInContext('completedQuestionIds.size', context), 4, 'round tracking is preserved');
assert.equal(vm.runInContext(`matchedAnswerIds.has(${lastAnswer})`, context), true);
assert.equal(activeQ().length, 2, 'the next round is dealt only after the whole board is solved');
assert.equal(pendingQ().length, 0, 'the new round consumes the pending pairs');
assert.equal(activeA().length, 2, 'the new round has its own independently shuffled answers');
assert.deepEqual(new Set(activeA()), new Set(activeQ().flatMap(answersFor)));
for (const oldQuestion of [firstQuestion, lastQuestion]) {
  assert.ok(!activeQ().includes(oldQuestion));
}
console.log('Match round checks passed');
