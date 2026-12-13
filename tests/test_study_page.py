"""Study page initialization and keyboard interaction regressions."""

from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from services import add_card, create_deck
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


class StudyPageTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        with self.app.app_context():
            owner_id = self.user_session('study_page_owner')
            empty = create_deck(owner_id, 'Empty study deck', is_public=True)
            one = create_deck(owner_id, 'Single study deck', is_public=True)
            add_card(one.deck_id, 'Only question', ['Only answer'])
            two = create_deck(owner_id, 'Two study cards', is_public=True)
            add_card(two.deck_id, 'Question A', ['Answer A'])
            add_card(two.deck_id, 'Question B', ['Answer B'])
            self.empty_id, self.one_id, self.two_id = empty.deck_id, one.deck_id, two.deck_id

    def _scripts(self, response):
        parser = _Scripts()
        parser.feed(response.get_data(as_text=True))
        return parser.scripts

    def test_focus_controls_only_appear_with_playable_cards(self):
        # The deck picker stays usable before a session starts.
        self.assertNotIn(b'focus-start', self.client.get('/view').data)
        for mode in ('study', 'master', 'match'):
            page = self.client.get('/decks/two-study-cards/' + mode)
            self.assertIn(b'focus-start', page.data)
            self.assertIn(b'focus-exit', page.data)
            self.assertIn(b'/static/practice.js?v=', page.data)

    def test_swiping_decks_uses_personal_or_public_order_and_skips_empty_decks(self):
        # The personal picker lists oldest first. The public library lists newest first.
        path = '/decks/single-study-deck/study'
        owner_page = self.client.get(path).data
        # Deck links must be understandable without interpreting an arrow icon.
        self.assertIn(b'Next deck', owner_page)
        self.assertIn(b'Study options', owner_page)
        self.assertIn(b'<option value="typed">Type answers</option>', owner_page)
        self.assertIn(b'class="btn-surface" id="nextDeck"', owner_page)
        self.assertNotIn(b'id="previousDeck"', owner_page)
        self.assertIn(b'href="/decks/two-study-cards/study"', owner_page)
        guest_page = self.app.test_client().get(path).data
        self.assertIn(b'Previous deck', guest_page)
        self.assertIn(b'class="btn-surface" id="previousDeck"', guest_page)
        self.assertNotIn(b'id="nextDeck"', guest_page)
        self.assertNotIn(b'href="/decks/empty-study-deck/study"', guest_page)

    def test_matching_board_keeps_both_sides_in_one_activity(self):
        # The two stacks need their own headings even when hints change mid-game.
        page = self.client.get('/decks/two-study-cards/match').data
        self.assertIn(b'practice-panel matching-panel', page)
        self.assertIn(b'id="questionStack"', page)
        self.assertIn(b'id="answerStack"', page)

    def test_game_pickers_skip_unused_game_scripts(self):
        # The first visit should not download board logic until there is a deck.
        self.assertNotIn(b'function renderMatchBoard', self.client.get('/match').data)
        self.assertNotIn(b'function shuffleCards', self.client.get('/reorder').data)
        self.assertIn(b'function renderMatchBoard', self.client.get('/decks/two-study-cards/match').data)

    def test_empty_deck_has_no_active_study_script(self):
        response = self.client.get(f'/view?deck_id={self.empty_id}', follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'This deck is empty.', response.data)
        self.assertNotIn(b'Loading...', response.data)
        self.assertFalse(any('const currentCards' in body for _, body in self._scripts(response)))

    def test_study_script_waits_for_deferred_shared_renderer_under_csp(self):
        response = self.client.get(f'/view?deck_id={self.one_id}', follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Single study deck (1 card)', response.data)
        # A single deck needs no extra headings above the question and answer.
        self.assertNotIn(b'id="promptSource"', response.data)
        self.assertNotIn(b'id="answerLabel"', response.data)
        scripts = self._scripts(response)
        shared_index = next(index for index, (attrs, _) in enumerate(scripts)
                            if 'app.js' in attrs.get('src', ''))
        study_index = next(index for index, (_, body) in enumerate(scripts)
                           if 'const currentCards' in body)
        self.assertLess(shared_index, study_index)
        self.assertIn('defer', scripts[shared_index][0])
        self.assertIn('DOMContentLoaded', scripts[study_index][1])
        nonce = scripts[study_index][0]['nonce']
        self.assertIn(f"'nonce-{nonce}'", response.headers['Content-Security-Policy'])
        self.assertIn('Only question', scripts[study_index][1])

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed for the Study script harness')
    def test_study_script_focus_and_navigation_behavior(self):
        response = self.client.get(f'/view?deck_id={self.two_id}', follow_redirects=True)
        script = next(body for _, body in self._scripts(response) if 'const currentCards' in body)
        harness = Path(__file__).with_name('study_interactions.cjs')
        result = subprocess.run(
            ['node', str(harness)], input=json.dumps({'script': script}),
            text=True, capture_output=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Study script interaction checks passed', result.stdout)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed for the Study script harness')
    def test_single_card_restart_hides_the_answer(self):
        response = self.client.get(f'/view?deck_id={self.one_id}', follow_redirects=True)
        script = next(body for _, body in self._scripts(response) if 'const currentCards' in body)
        harness = Path(__file__).with_name('study_interactions.cjs')
        result = subprocess.run(
            ['node', str(harness)], input=json.dumps({'script': script, 'single': True}),
            text=True, capture_output=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Study script interaction checks passed', result.stdout)
