"""Regression coverage for ten-question client-side quiz pagination."""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from models import Quiz, QuizOption, QuizQuestion, db
from tests.support import CardsTestCase


PAGER_HARNESS = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(process.env.QUIZ_SCRIPT_PATH, 'utf8');

function element() {
  return {
    hidden: false, disabled: false, checked: false, value: '', textContent: '',
    className: '', listeners: {}, children: [], scrolled: false,
    classList: { add() {} },
    addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); },
    dispatch(name) { for (const callback of this.listeners[name] || []) callback({ target: this }); },
    appendChild(child) { this.children.push(child); },
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    scrollIntoView() { this.scrolled = true; },
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

function createHarness({ questionCount, initialResult = null }) {
  const ids = Object.fromEntries([
    'quizError', 'quizSaveStatus', 'quizScore', 'submitQuiz', 'retryQuizSave',
    'retakeQuizForm', 'retryMissedQuizForm', 'retryQuestionIds', 'quizTimer',
    'quizPager', 'quizPrevPage', 'quizNextPage', 'quizPageStatus',
  ].map((id) => [id, element()]));
  ids.quizError.hidden = true;
  ids.retryQuizSave.hidden = true;
  ids.retakeQuizForm.hidden = true;
  ids.retryMissedQuizForm.hidden = true;
  ids.quizPager.hidden = true;
  ids.quizPageStatus.textContent = 'Page 1 of 1';

  const questions = [];
  const checkboxes = [];
  const typedInputs = [];
  const inputs = [];
  for (let index = 0; index < questionCount; index += 1) {
    const question = element();
    question.dataset = { questionId: String(index + 1) };
    question.feedback = element();
    question.feedback.hidden = true;
    const isTyped = index === 11;
    const checkbox = isTyped ? null : element();
    if (checkbox) {
      checkbox.value = `Answer ${index + 1}`;
      checkboxes.push(checkbox);
      inputs.push(checkbox);
    }
    const typedInput = isTyped ? element() : null;
    if (typedInput) {
      typedInputs.push(typedInput);
      inputs.push(typedInput);
    }
    question.querySelectorAll = (selector) => {
      if (selector === '.option-checkbox') return checkbox ? [checkbox] : [];
      if (selector === '.option-checkbox:checked') return checkbox && checkbox.checked ? [checkbox] : [];
      return [];
    };
    question.querySelector = (selector) => {
      if (selector === '.typed-answer') return typedInput;
      if (selector === '.feedback') return question.feedback;
      return null;
    };
    question.checkbox = checkbox;
    question.typedInput = typedInput;
    questions.push(question);
  }

  const requests = [];
  const storage = new Map();
  const documentListeners = {};
  const scoreResult = {
    success: true,
    score: questionCount,
    total: questionCount,
    results: [],
    timed_out: false,
    missed_question_ids: [],
  };
  const document = {
    visibilityState: 'visible',
    getElementById: (id) => ids[id],
    createElement: () => element(),
    createTextNode: (value) => ({ textContent: value }),
    addEventListener(name, callback) { documentListeners[name] = callback; },
    querySelectorAll(selector) {
      if (selector === '.quiz-question') return questions;
      if (selector === '.option-checkbox') return checkboxes;
      if (selector === '.typed-answer') return typedInputs;
      if (selector === '.quiz-question input') return inputs;
      if (selector === '.option-checkbox:checked') return checkboxes.filter((box) => box.checked);
      throw new Error(`Unexpected selector ${selector}`);
    },
  };
  const window = {
    quizConfig: {
      attemptToken: 'pager-token',
      attemptUrl: '/quiz/attempt/pager-token',
      deadlineAt: null,
      initialAnswers: {},
      initialResult,
      scoreUrl: '/score_quiz',
      saveUrl: '/quiz/answers',
    },
    cardsCsrfToken: 'csrf',
    cardsApp: { renderRichText(target, value) { target.textContent = value; } },
    location: { pathname: '/quiz/attempt/pager-token' },
    history: { replaceState() {} },
    setInterval() { return 1; },
    clearInterval() {},
    setTimeout,
    clearTimeout,
    addEventListener() {},
  };
  const context = {
    window,
    document,
    Date,
    sessionStorage: {
      getItem: (key) => (storage.has(key) ? storage.get(key) : null),
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: (key) => storage.delete(key),
    },
    fetch(url, options = {}) {
      const body = options.body ? JSON.parse(options.body) : null;
      requests.push({ url, body });
      if (url === '/quiz/answers') {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true, saved: true }) });
      }
      if (url === '/score_quiz') {
        return Promise.resolve({ ok: true, status: 200, json: async () => scoreResult });
      }
      if (url.includes('format=json')) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ success: true, finalized: false }) });
      }
      return Promise.reject(new Error(`Unexpected URL ${url}`));
    },
  };
  vm.runInNewContext(source, context, { filename: 'static/quiz.js' });
  documentListeners.DOMContentLoaded();
  return { ids, questions, checkboxes, typedInputs, inputs, requests, storage };
}

async function main() {
  const active = createHarness({ questionCount: 25 });
  assert.equal(active.ids.quizPager.hidden, false);
  assert.equal(active.ids.quizPageStatus.textContent, 'Page 1 of 3');
  assert.equal(active.ids.quizPrevPage.disabled, true);
  assert.equal(active.ids.quizNextPage.disabled, false);
  assert.equal(active.questions[0].hidden, false);
  assert.equal(active.questions[9].hidden, false);
  assert.equal(active.questions[10].hidden, true);
  assert.equal(active.questions[24].hidden, true);

  // Answering page 1 autosaves while later pages are still hidden.
  active.checkboxes[0].checked = true;
  active.checkboxes[0].dispatch('change');
  await tick(); await tick(); await tick();
  const firstSave = active.requests.filter((request) => request.url === '/quiz/answers').at(-1);
  assert.ok(firstSave);
  assert.deepEqual(firstSave.body.answers['1'], ['Answer 1']);
  assert.equal(active.storage.has('cards-quiz-draft:pager-token'), true);

  active.ids.quizNextPage.dispatch('click');
  assert.equal(active.ids.quizPageStatus.textContent, 'Page 2 of 3');
  assert.equal(active.questions[0].hidden, true);
  assert.equal(active.questions[10].hidden, false);
  assert.equal(active.questions[19].hidden, false);
  assert.equal(active.questions[20].hidden, true);
  assert.equal(active.ids.quizPrevPage.disabled, false);
  assert.equal(active.ids.quizNextPage.disabled, false);
  assert.equal(active.questions[10].scrolled, true);

  // Typed answers on another page are saved alongside page 1 choices.
  active.typedInputs[0].value = 'Typed on page 2';
  active.typedInputs[0].dispatch('input');
  active.typedInputs[0].dispatch('blur');
  await tick(); await tick(); await tick();
  const typedSave = active.requests.filter((request) => request.url === '/quiz/answers').at(-1);
  assert.deepEqual(typedSave.body.answers['1'], ['Answer 1']);
  assert.deepEqual(typedSave.body.answers['12'], ['Typed on page 2']);

  active.ids.quizNextPage.dispatch('click');
  assert.equal(active.ids.quizPageStatus.textContent, 'Page 3 of 3');
  assert.equal(active.ids.quizNextPage.disabled, true);
  assert.equal(active.questions[20].hidden, false);
  assert.equal(active.questions[24].hidden, false);
  assert.equal(active.questions[19].hidden, true);

  active.checkboxes.at(-1).checked = true;
  active.checkboxes.at(-1).dispatch('change');
  await tick(); await tick(); await tick();

  // Scoring receives answers from every page, not just the visible one.
  active.ids.submitQuiz.dispatch('click');
  await tick(); await tick(); await tick();
  const scored = active.requests.filter((request) => request.url === '/score_quiz').at(-1);
  assert.ok(scored);
  assert.equal(Object.keys(scored.body.answers).length, 25);
  assert.deepEqual(scored.body.answers['1'], ['Answer 1']);
  assert.deepEqual(scored.body.answers['12'], ['Typed on page 2']);
  assert.deepEqual(scored.body.answers['25'], ['Answer 25']);
  assert.equal(active.ids.quizScore.children[0].textContent, 'Your Score: 25 / 25');
  assert.equal(active.ids.submitQuiz.hidden, true);
  assert.equal(active.ids.retakeQuizForm.hidden, false);
  assert.equal(active.ids.retryMissedQuizForm.hidden, true);
  assert.equal(active.inputs.every((input) => input.disabled), true);
  assert.equal(active.storage.has('cards-quiz-draft:pager-token'), false);

  // Result pages remain navigable so feedback on every page can be reviewed.
  assert.equal(active.ids.quizPager.hidden, false);
  active.ids.quizPrevPage.dispatch('click');
  assert.equal(active.ids.quizPageStatus.textContent, 'Page 2 of 3');
  assert.equal(active.questions[10].hidden, false);
  assert.equal(active.questions[20].hidden, true);
  active.ids.quizPrevPage.dispatch('click');
  assert.equal(active.ids.quizPageStatus.textContent, 'Page 1 of 3');
  assert.equal(active.ids.quizPrevPage.disabled, true);
  assert.equal(active.questions[0].hidden, false);

  // Ten or fewer questions render as one page and hide the pager.
  const single = createHarness({ questionCount: 10 });
  assert.equal(single.ids.quizPager.hidden, true);
  assert.equal(single.ids.quizPageStatus.textContent, 'Page 1 of 1');
  assert.equal(single.ids.quizPrevPage.disabled, true);
  assert.equal(single.ids.quizNextPage.disabled, true);
  assert.equal(single.questions.every((question) => !question.hidden), true);

  // A recovered final result can still page to later feedback.
  const restored = createHarness({
    questionCount: 15,
    initialResult: {
      score: 1,
      total: 15,
      results: [{ id: '15', is_correct: true, correct_answers: ['Answer 15'], explanation: '' }],
      timed_out: false,
      missed_question_ids: [],
    },
  });
  assert.equal(restored.ids.quizPager.hidden, false);
  assert.equal(restored.ids.quizPageStatus.textContent, 'Page 1 of 2');
  assert.equal(restored.ids.quizNextPage.disabled, false);
  assert.equal(restored.questions[0].hidden, false);
  assert.equal(restored.questions[14].hidden, true);
  assert.equal(restored.ids.retakeQuizForm.hidden, false);
  assert.equal(restored.inputs.every((input) => input.disabled), true);
  restored.ids.quizNextPage.dispatch('click');
  assert.equal(restored.ids.quizPageStatus.textContent, 'Page 2 of 2');
  assert.equal(restored.questions[14].hidden, false);
  assert.equal(restored.ids.quizNextPage.disabled, true);
  assert.equal(restored.questions[14].feedback.hidden, false);
  assert.ok(restored.questions[14].feedback.children.some((child) => child.textContent === 'Correct'));

  console.log('Quiz pager checks passed');
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
'''


class QuizPagerTests(CardsTestCase):
    def _started_quiz_page(self, question_count=12):
        user_id = self.user_session('pager_owner')
        with self.app.app_context():
            quiz = Quiz(owned_by=user_id, title='Paged quiz', is_public=True)
            for index in range(question_count):
                question = QuizQuestion(
                    question=f'Paged question {index + 1}?', type='dynamic',
                )
                question.options = [
                    QuizOption(text=f'Choice {index + 1}', is_correct=True),
                    QuizOption(text=f'Other choice {index + 1}', is_correct=True),
                ]
                quiz.questions.append(question)
            db.session.add(quiz)
            db.session.commit()
            quiz_id = quiz.quiz_id
        self.csrf()
        response = self.client.post(
            '/quiz/start',
            data={
                'csrf_token': 'contract-csrf-token',
                'quiz_source': f'custom:{quiz_id}',
                'time_limit_seconds': '300',
            },
        )
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_quiz_template_renders_labeled_bottom_pager_for_all_questions(self):
        page = self._started_quiz_page()

        # Every question stays in the page so client-side paging keeps all answers.
        self.assertEqual(page.count('class="quiz-question-shell quiz-question"'), 12)
        self.assertIn('Paged question 12?', page)
        self.assertIn('id="quizTimer"', page)

        pager_tag = re.search(r'<nav[^>]*id="quizPager"[^>]*>', page).group(0)
        self.assertIn('aria-label="Quiz pages"', pager_tag)
        self.assertIn('hidden', pager_tag)
        self.assertIn('role="status"', page)
        self.assertIn('id="quizPageStatus"', page)
        self.assertIn('aria-live="polite"', page)
        self.assertIn('Page 1 of 1', page)

        prev_tag = re.search(r'<button[^>]*id="quizPrevPage"[^>]*>', page).group(0)
        next_tag = re.search(r'<button[^>]*id="quizNextPage"[^>]*>', page).group(0)
        for tag, label in ((prev_tag, 'Previous page'), (next_tag, 'Next page')):
            self.assertIn('type="button"', tag)
            self.assertIn(f'aria-label="{label}"', tag)
        self.assertIn('←', page)
        self.assertIn('→', page)

        # The pager sits below the questions, above scoring and submit controls.
        last_question = page.rfind('class="quiz-question-shell quiz-question"')
        pager = page.index('id="quizPager"')
        score = page.index('id="quizScore"')
        submit = page.index('id="submitQuiz"')
        self.assertLess(last_question, pager)
        self.assertLess(pager, score)
        self.assertLess(score, submit)
        self.assertIn('id="retakeQuizForm"', page)
        self.assertIn('id="retryMissedQuizForm"', page)
        self.assertIn('saveUrl', page)

    def test_quiz_script_wires_pager_before_recovered_results(self):
        source = (Path(__file__).resolve().parents[1] / 'static' / 'quiz.js').read_text(
            encoding='utf-8',
        )
        self.assertIn('const PAGE_SIZE = 10;', source)
        initialize = source[source.index('function initialize()'):]
        self.assertIn('setupPager();', initialize)
        self.assertLess(
            initialize.index('setupPager();'),
            initialize.index('if (config.initialResult)'),
        )

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed for the quiz pager harness')
    def test_quiz_pager_preserves_answers_and_result_navigation(self):
        script = Path(__file__).resolve().parents[1] / 'static' / 'quiz.js'
        env = dict(os.environ, QUIZ_SCRIPT_PATH=str(script))
        with TemporaryDirectory() as temporary_directory:
            harness = Path(temporary_directory) / 'quiz_pager_harness.cjs'
            harness.write_text(PAGER_HARNESS, encoding='utf-8')
            result = subprocess.run(
                ['node', str(harness)],
                text=True, capture_output=True, timeout=10, check=False, env=env,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Quiz pager checks passed', result.stdout)
