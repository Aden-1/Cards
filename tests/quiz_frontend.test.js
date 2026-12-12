/* Execute the shipped quiz script against deterministic DOM and transport fakes. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'quiz.js'), 'utf8');
const result = { success: true, score: 1, total: 1, results: [{
  id: '1', is_correct: true, correct_answers: ['Paris'], explanation: '',
}], timed_out: false, missed_question_ids: [] };

function element() {
  return {
    hidden: false, disabled: false, checked: false, value: '', textContent: '',
    listeners: {}, classList: { add() {} }, children: [],
    addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); },
    dispatch(name) { for (const callback of this.listeners[name] || []) callback(); },
    appendChild(child) { this.children.push(child); },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    querySelectorAll(selector) {
      if (selector === '.option-checkbox') return [this.checkbox];
      if (selector === '.option-checkbox:checked') return this.checkbox.checked ? [this.checkbox] : [];
      return [];
    },
    querySelector(selector) {
      if (selector === '.typed-answer') return null;
      if (selector === '.feedback') return this.feedback;
      return null;
    },
  };
}

function setup(fetchImpl, deadlineAt = null) {
  const ids = Object.fromEntries([
    'quizError', 'quizSaveStatus', 'quizScore', 'submitQuiz', 'retryQuizSave',
    'retakeQuizForm', 'retryMissedQuizForm', 'retryQuestionIds', 'quizTimer',
  ].map((id) => [id, element()]));
  ids.quizError.hidden = true;
  ids.retryQuizSave.hidden = true;
  const checkbox = element();
  checkbox.value = 'Paris';
  const question = element();
  question.dataset = { questionId: '1' };
  question.checkbox = checkbox;
  question.feedback = element();
  const listeners = {};
  const storage = new Map();
  let now = Date.parse('2030-09-17T12:00:00Z');
  let intervalCallback;
  const calls = [];
  const document = {
    visibilityState: 'visible',
    getElementById: (id) => ids[id],
    createElement: element,
    createTextNode: (value) => ({ textContent: value }),
    querySelectorAll(selector) {
      if (selector === '.quiz-question') return [question];
      if (selector === '.quiz-question input' || selector === '.option-checkbox') return [checkbox];
      if (selector === '.typed-answer') return [];
      throw Error(`Unexpected selector ${selector}`);
    },
    addEventListener(name, callback) { listeners[name] = callback; },
  };
  const FakeDate = class extends Date { static now() { return now; } };
  const window = {
    quizConfig: {
      attemptToken: 'test-token', attemptUrl: '/quiz/attempt/test-token',
      deadlineAt, initialAnswers: {}, initialResult: null,
      scoreUrl: '/score_quiz', saveUrl: '/quiz/answers',
    },
    cardsCsrfToken: 'csrf',
    cardsApp: { renderRichText(target, value) { target.textContent = value; } },
    location: { pathname: '/quiz/start' },
    history: { replaceState() {} },
    setInterval(callback) { intervalCallback = callback; return 1; },
    clearInterval() {}, setTimeout, clearTimeout,
    addEventListener(name, callback) { listeners[name] = callback; },
  };
  const context = {
    window, document, Date: FakeDate, sessionStorage: {
      getItem: (key) => storage.get(key) || null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: (key) => storage.delete(key),
    },
    fetch(url, options) { calls.push({ url, options }); return fetchImpl(url, options); },
  };
  vm.runInNewContext(source, context, { filename: 'static/quiz.js' });
  listeners.DOMContentLoaded();
  return {
    ids, checkbox, question, calls, storage,
    clickSubmit() { ids.submitQuiz.dispatch('click'); },
    clickAnswer() { checkbox.checked = true; checkbox.dispatch('change'); },
    advance(ms) { now += ms; if (intervalCallback) intervalCallback(); },
    throttle(ms) { now += ms; },
    hideAndShow() {
      document.visibilityState = 'hidden'; listeners.visibilitychange();
      document.visibilityState = 'visible'; listeners.visibilitychange();
    },
  };
}

const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
const tick = () => new Promise((resolve) => setImmediate(resolve));

async function main() {
  // Double-clicks share the in-flight request, and an HTTP error releases the button.
  let release;
  const pending = new Promise((resolve) => { release = resolve; });
  let scoreCalls = 0;
  const http = setup((url) => {
    if (url.includes('format=json')) return Promise.resolve(json({ success: true, finalized: false }));
    scoreCalls += 1;
    return scoreCalls === 1 ? pending : Promise.resolve(json(result));
  });
  http.checkbox.checked = true;
  http.clickSubmit(); http.clickSubmit();
  assert.equal(scoreCalls, 1);
  release(json({ error: 'Temporary server error' }, 503));
  await tick(); await tick();
  assert.equal(http.ids.submitQuiz.disabled, false);
  assert.equal(http.checkbox.checked, true);
  assert.match(http.ids.quizError.textContent, /Retry submission/);
  http.clickSubmit(); await tick(); await tick();
  assert.equal(scoreCalls, 2);
  assert.match(http.ids.quizScore.children[0].textContent, /1 \/ 1/);

  // Invalid JSON after an uncommitted request is actionable and retryable.
  let invalidCalls = 0;
  const invalid = setup((url) => {
    if (url.includes('format=json')) return Promise.resolve(json({ success: true, finalized: false }));
    invalidCalls += 1;
    return Promise.resolve(invalidCalls === 1
      ? { ok: true, status: 200, json: async () => { throw Error('bad JSON'); } }
      : json(result));
  });
  invalid.clickSubmit(); await tick(); await tick();
  assert.match(invalid.ids.quizError.textContent, /could not be read/);
  invalid.clickSubmit(); await tick(); await tick();
  assert.equal(invalidCalls, 2);
  assert.equal(invalid.ids.retakeQuizForm.hidden, false);

  // A rejected transport with no committed result also leaves retry available.
  let offlineCalls = 0;
  const offline = setup((url) => {
    if (url.includes('format=json')) return Promise.resolve(json({ success: true, finalized: false }));
    offlineCalls += 1;
    return offlineCalls === 1 ? Promise.reject(Error('offline')) : Promise.resolve(json(result));
  });
  offline.clickSubmit(); await tick(); await tick();
  assert.equal(offline.ids.submitQuiz.disabled, false);
  assert.match(offline.ids.quizError.textContent, /offline/);
  offline.clickSubmit(); await tick(); await tick();
  assert.equal(offlineCalls, 2);

  // A lost successful response is recovered via the owner-only status request.
  let recoveryCalls = 0;
  const lost = setup((url) => {
    recoveryCalls += 1;
    return url.includes('format=json')
      ? Promise.resolve(json({ success: true, finalized: true, result }))
      : Promise.reject(Error('network response lost'));
  });
  lost.clickSubmit(); await tick(); await tick();
  assert.equal(recoveryCalls, 2);
  assert.equal(lost.ids.retakeQuizForm.hidden, false);
  assert.equal(lost.ids.quizError.hidden, true);

  // A failed answer save keeps the local draft and exposes a retry control.
  let saveCalls = 0;
  const save = setup((url) => {
    if (url === '/quiz/answers') {
      saveCalls += 1;
      return saveCalls === 1 ? Promise.reject(Error('offline')) : Promise.resolve(json({ success: true, saved: true }));
    }
    return Promise.resolve(json(result));
  });
  save.clickAnswer(); await tick(); await tick();
  assert.equal(save.ids.retryQuizSave.hidden, false);
  assert.equal(JSON.parse(save.storage.get('cards-quiz-draft:test-token'))['1'][0], 'Paris');
  save.ids.retryQuizSave.dispatch('click'); await tick(); await tick();
  assert.equal(saveCalls, 2);
  assert.equal(save.ids.retryQuizSave.hidden, true);

  // A throttled/background tab compares the absolute deadline on resume.
  let automaticBody;
  const timed = setup((url, options) => {
    if (url === '/score_quiz') automaticBody = JSON.parse(options.body);
    return Promise.resolve(json(result));
  }, '2030-09-17T12:05:00Z');
  timed.checkbox.checked = true;
  timed.throttle(301000);
  timed.hideAndShow();
  await tick(); await tick();
  assert.equal(automaticBody.answers['1'][0], 'Paris');
  assert.equal(timed.checkbox.disabled, true);
  assert.equal(timed.ids.quizTimer.hidden, true);
  assert.equal(timed.ids.retakeQuizForm.hidden, false);
  console.log('quiz frontend: HTTP/network retry, invalid JSON, lost response, save retry, double-click, background expiry passed');
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
