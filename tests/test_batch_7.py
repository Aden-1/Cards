"""Timestamp localization and date-only display regression tests."""

from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from models import ExamPlan, QuizResult, db
from services import create_deck
from tests.support import CardsTestCase


LOCAL_TIME_HARNESS = r'''
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(process.env.LOCAL_TIME_SCRIPT_PATH, 'utf8');
const formats = [];

function FakeDateTimeFormat(locale, options) {
  formats.push(options);
  this.format = function (date) {
    const iso = date.toISOString();
    if (iso.startsWith('2030-09-18')) throw new Error('locale failure');
    return (options.timeZone === 'UTC' ? 'utc-date:' : 'local:') + iso;
  };
}

function makeTime(datetime, text) {
  return {
    attributes: { datetime }, dataset: {}, textContent: text, title: '',
    getAttribute(name) { return this.attributes[name] || null; },
  };
}

const times = [
  makeTime('2030-09-17T12:30:45', '2030-09-17 12:30:45 UTC'),
  makeTime('2030-09-17T12:30:45.123456', '2030-09-17 12:30:45 UTC'),
  makeTime('2030-09-17 12:30:45+00:00', '2030-09-17 12:30:45 UTC'),
  makeTime('2030-09-18T12:00:00Z', '2030-09-18 12:00:00 UTC'),
];
const dates = [
  makeTime('2030-09-17', '2030-09-17'),
  makeTime('2030-02-31', '2030-02-31'),
];
const listeners = {};
const document = {
  readyState: 'complete',
  querySelectorAll(selector) {
    if (selector === 'time[data-local-time]') return times;
    if (selector === 'time[data-local-date]') return dates;
    throw new Error(`Unexpected selector ${selector}`);
  },
  addEventListener(name, callback) { listeners[name] = callback; },
};
const window = {};
const context = {
  window, document, Date, Intl: { DateTimeFormat: FakeDateTimeFormat },
};
vm.runInNewContext(source, context, { filename: 'static/local-time.js' });

assert.equal(typeof window.cardsLocalTime.localize, 'function');
assert.equal(times[0].textContent, 'local:2030-09-17T12:30:45.000Z');
assert.equal(times[0].title, '2030-09-17 12:30:45 UTC');
assert.equal(times[0].dataset.localized, 'true');
assert.equal(times[0].dataset.utcFallback, '2030-09-17 12:30:45 UTC');
assert.equal(times[1].textContent, 'local:2030-09-17T12:30:45.123Z');
assert.equal(times[2].textContent, 'local:2030-09-17T12:30:45.000Z');
assert.equal(times[3].textContent, '2030-09-18 12:00:00 UTC');
assert.equal(times[3].dataset.localized, undefined);
assert.equal(dates[0].textContent, 'utc-date:2030-09-17T00:00:00.000Z');
assert.equal(dates[0].title, '2030-09-17');
assert.equal(dates[1].textContent, '2030-02-31');
assert.equal(dates[1].dataset.localized, undefined);
assert.ok(formats.some((options) => options.dateStyle === 'medium' &&
  options.timeStyle === 'short' && !options.timeZone));
assert.ok(formats.some((options) => options.dateStyle === 'medium' &&
  options.timeZone === 'UTC'));

// AJAX updates localize freshly inserted elements and leave done ones untouched.
const ajaxTime = makeTime('2030-09-19T08:00:00', '2030-09-19 08:00:00 UTC');
times.push(ajaxTime);
listeners.cardsUpdated();
assert.equal(ajaxTime.textContent, 'local:2030-09-19T08:00:00.000Z');
assert.equal(ajaxTime.dataset.localized, 'true');
const alreadyLocalized = times[0].textContent;
listeners.cardsUpdated();
assert.equal(times[0].textContent, alreadyLocalized);

const scopedTime = makeTime('2030-09-20T00:00:00Z', '2030-09-20 00:00:00 UTC');
scopedTime.querySelectorAll = () => [];
scopedTime.matches = (selector) => selector === 'time[data-local-time]';
window.cardsLocalTime.localize(scopedTime);
assert.equal(scopedTime.textContent, 'local:2030-09-20T00:00:00.000Z');
console.log('Local time checks passed');
'''


class Batch7TimestampLocalizationTests(CardsTestCase):
    def test_quiz_history_and_detail_use_explicit_utc_time_markup(self):
        user_id = self.user_session('timestamp-history-owner')
        with self.app.app_context():
            result = QuizResult(
                user_id=user_id,
                source_type='deck',
                source_id=1,
                source_title='History Timestamp Deck',
                score=1,
                question_count=2,
                question_results_json='[]',
                completed_at=datetime(2030, 9, 17, 12, 30, 45),
            )
            db.session.add(result)
            db.session.commit()
            result_id = result.result_id

        history = self.client.get('/quiz/history').get_data(as_text=True)
        self.assertIn(
            '<time datetime="2030-09-17T12:30:45Z" data-local-time>'
            '2030-09-17 12:30:45 UTC</time>',
            history,
        )
        self.assertIn('local-time.js?v=', history)

        detail = self.client.get(f'/quiz/history/{result_id}').get_data(as_text=True)
        self.assertIn(
            '<time datetime="2030-09-17T12:30:45Z" data-local-time>'
            '2030-09-17 12:30:45 UTC</time>',
            detail,
        )
        self.assertIn('local-time.js?v=', detail)

    def test_dashboard_keeps_exam_deadline_as_date_only(self):
        user_id = self.user_session('timestamp-dashboard-owner')
        exam_date = datetime.now(timezone.utc).date() + timedelta(days=10)
        with self.app.app_context():
            deck = create_deck(user_id, 'Exam Deadline Deck')
            db.session.add(ExamPlan(
                user_id=user_id,
                deck_id=deck.deck_id,
                start_date=date.today(),
                exam_date=exam_date,
            ))
            db.session.commit()

        page = self.client.get('/dashboard').get_data(as_text=True)
        self.assertIn(
            f'<time datetime="{exam_date.isoformat()}" data-local-date>'
            f'{exam_date.isoformat()}</time>',
            page,
        )
        self.assertNotIn('data-local-time', page)
        self.assertIn('local-time.js?v=', page)

    def test_account_loads_localizer_and_public_home_stays_targeted(self):
        self.assertNotIn('local-time.js', self.client.get('/').get_data(as_text=True))
        self.user_session('timestamp-account-owner')
        account = self.client.get('/account').get_data(as_text=True)
        self.assertIn('local-time.js?v=', account)

    def test_local_time_script_handles_utc_fallback_ajax_and_date_only_values(self):
        source = (
            Path(__file__).resolve().parents[1] / 'static' / 'local-time.js'
        ).read_text(encoding='utf-8')
        self.assertIn("time[data-local-time]", source)
        self.assertIn("time[data-local-date]", source)
        self.assertIn('Intl.DateTimeFormat', source)
        self.assertIn("dateStyle: 'medium'", source)
        self.assertIn("timeStyle: 'short'", source)
        self.assertIn("timeZone: 'UTC'", source)
        self.assertIn("document.addEventListener('cardsUpdated'", source)
        self.assertIn("value.replace(' ', 'T') + 'Z'", source)
        self.assertIn('element.dataset.utcFallback', source)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed for the local time harness')
    def test_local_time_script_runtime_parsing_and_ajax(self):
        script = Path(__file__).resolve().parents[1] / 'static' / 'local-time.js'
        env = dict(os.environ, LOCAL_TIME_SCRIPT_PATH=str(script))
        with TemporaryDirectory() as temporary_directory:
            harness = Path(temporary_directory) / 'local_time_harness.cjs'
            harness.write_text(LOCAL_TIME_HARNESS, encoding='utf-8')
            result = subprocess.run(
                ['node', str(harness)],
                text=True, capture_output=True, timeout=10, check=False, env=env,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Local time checks passed', result.stdout)
