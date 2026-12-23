"""Timestamp localization and date-only display regression tests."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from models import ExamPlan, QuizResult, db
from services import create_deck
from tests.support import CardsTestCase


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
