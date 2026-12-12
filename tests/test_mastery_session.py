"""Regression coverage for bounded client-side mastery round state."""

from services import add_card, create_deck, create_user
from tests.support import CardsTestCase


class MasterySessionTests(CardsTestCase):
    def test_practice_has_its_own_short_rate_limit(self):
        owner = self.user_session('practice_limits')
        with self.app.app_context():
            deck = create_deck(owner, 'Practice')
            card = add_card(deck.deck_id, 'Question', ['Answer'])
            data = {'deck_id': deck.deck_id, 'card_id': card.card_id, 'rating': 'understood'}

        # A strict edit budget should not prevent a second rating.
        limits = self.app.config['RATE_LIMITS']
        limits['content_mutation'] = '1 per hour'
        limits['study_rating'] = '2 per minute'
        for _ in range(2):
            self.assertEqual(self.client.post('/master/rate', data=data, headers=self.csrf()).status_code, 302)
        limited = self.client.post('/master/rate', data=data, headers=self.csrf())
        self.assertEqual(limited.status_code, 429)
        self.assertIn('Retry-After', limited.headers)
        self.assertIn(b'Return to practice', limited.data)

    def test_mastery_round_uses_one_compact_deck_bound_bitset(self):
        with self.app.app_context():
            user = create_user('mastery_cookie_user', 'password12345')
            deck = create_deck(user.user_id, 'Mastery cookie deck')
            cards = [add_card(deck.deck_id, f'Question {index}', [f'Answer {index}']) for index in range(3)]
            user_id = user.user_id
            auth_version = user.auth_version
            deck_id = deck.deck_id
            first_card_id = cards[0].card_id

        with self.client.session_transaction() as current_session:
            current_session.update({
                'user_id': user_id,
                'auth_version': auth_version,
                'csrf_token': 'contract-csrf-token',
                'master_seen_cards': {
                    str(deck_id): list(range(500)),
                    'another-deck': list(range(500, 1000)),
                },
            })

        response = self.client.get(f'/master?deck_id={deck_id}', follow_redirects=True)
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as current_session:
            self.assertNotIn('master_seen_cards', current_session)
            state = current_session['master_round_state']
            self.assertEqual(state['deck_id'], deck_id)
            self.assertEqual(state['seen_bits'], '0')

        response = self.client.post('/master/rate', data={
            'deck_id': deck_id,
            'card_id': first_card_id,
            'rating': 'still_learning',
            'csrf_token': 'contract-csrf-token',
        })
        self.assertEqual(response.status_code, 302)
        with self.client.session_transaction() as current_session:
            state = current_session['master_round_state']
            self.assertEqual(state['deck_id'], deck_id)
            self.assertEqual(state['seen_bits'], '1')
            serialized = self.app.session_interface.get_signing_serializer(self.app).dumps(
                dict(current_session)
            )
            self.assertLess(len(serialized), 1000)
