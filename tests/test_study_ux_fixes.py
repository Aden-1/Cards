"""Regression coverage for study-mode UX fixes."""

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess

from models import CardMasteryProgress, Deck, db
from services import add_card, create_deck, record_mastery_rating
from tests.support import CardsTestCase


class _Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self._attributes = None
        self._body = []

    def handle_starttag(self, tag, attrs):
        if tag == 'script':
            self._attributes = dict(attrs)
            self._body = []

    def handle_data(self, data):
        if self._attributes is not None:
            self._body.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self._attributes is not None:
            self.scripts.append((self._attributes, ''.join(self._body)))
            self._attributes = None


class StudyUxTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.user_session('study_ux_owner')
        with self.app.app_context():
            deck = create_deck(self.owner, 'Study UX Deck', is_public=True)
            self.deck_id = deck.deck_id
            self.deck_slug = deck.slug
            self.cards = [
                add_card(deck.deck_id, f'Question {index}', [f'Answer {index}'])
                for index in range(6)
            ]

    def test_strategy_explanations_are_visible_and_live(self):
        master_page = self.client.get(f'/decks/{self.deck_slug}/master').get_data(as_text=True)
        self.assertIn('id="masteryStrategyHelp"', master_page)
        self.assertIn('aria-live="polite"', master_page)
        self.assertNotIn('Strategy <span', master_page)
        self.assertIn("strategyHelp.textContent", master_page)
        self.assertNotIn("strategyHelp.title", master_page)

        match_page = self.client.get(f'/decks/{self.deck_slug}/match').get_data(as_text=True)
        self.assertIn('id="matchStrategyHelp"', match_page)
        self.assertIn('aria-live="polite"', match_page)
        self.assertNotIn('Strategy <span', match_page)
        self.assertIn('help.textContent', match_page)
        self.assertNotIn('help.title', match_page)

        guest_page = self.app.test_client().get(
            f'/decks/{self.deck_slug}/match'
        ).get_data(as_text=True)
        self.assertIn('id="matchStrategyHelp"', guest_page)
        self.assertIn('aria-live="polite"', guest_page)
        self.assertNotIn('Strategy <span', guest_page)

    def test_due_decks_use_compact_rows_and_keep_review_all(self):
        long_title = 'DueDeck' + ('X' * 160)
        with self.app.app_context():
            card = add_card(self.deck_id, 'Scheduled card', ['Answer'])
            db.session.get(Deck, self.deck_id).description = long_title
            record_mastery_rating(self.owner, self.deck_id, card.card_id, 'dont_know')
            CardMasteryProgress.query.filter_by(user_id=self.owner, card_id=card.card_id).update({
                CardMasteryProgress.next_review_at: (
                    datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
                ),
            })
            db.session.commit()

        page = self.client.get(f'/decks/{self.deck_slug}/master').get_data(as_text=True)
        self.assertEqual(page.count('id="masteryStrategyHelp"'), 1)
        self.assertIn('Decks Due for Review', page)
        self.assertNotIn('Due now', page)
        self.assertIn('class="due-deck-link"', page)
        self.assertIn('class="due-deck-name"', page)
        self.assertIn(long_title, page)
        self.assertIn('class="due-deck-count">1 due</span>', page)
        self.assertIn(f'href="/decks/{self.deck_slug}/master?strategy=spaced"', page)
        self.assertIn('class="due-review-action"', page)
        self.assertIn('Review all due cards', page)
        self.assertEqual(page.count('Review all due cards'), 1)
        self.assertLess(page.index('due-deck-link'), page.index('due-review-action'))

        css = (Path(__file__).resolve().parent.parent / 'static' / 'app.css').read_text(
            encoding='utf-8'
        )
        self.assertIn('.due-deck-list', css)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr));', css)
        self.assertIn('overflow-wrap: anywhere', css)
        self.assertIn('.strategy-help', css)

    def test_match_rounds_do_not_replace_pairs_mid_board(self):
        page = self.client.get(f'/decks/{self.deck_slug}/match').get_data(as_text=True)
        script = next(body for _, body in self._scripts_from_text(page) if 'function renderMatchBoard' in body)
        self.assertIn('function dealRound', script)
        self.assertIn('shuffleArray(roundQuestionIds)', script)
        if not shutil.which('node'):
            self.skipTest('Node.js is needed for the Match script harness')
        harness = Path(__file__).with_name('match_round_harness.cjs')
        result = subprocess.run(
            ['node', str(harness)], input=json.dumps({'script': script}),
            text=True, capture_output=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Match round checks passed', result.stdout)

    def _scripts_from_text(self, html):
        parser = _Scripts()
        parser.feed(html)
        return parser.scripts
