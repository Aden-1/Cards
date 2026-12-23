"""Picker deck counts stay accurate for collaborators and owners."""

from cards import routes
from models import DeckCollaborator, db
from services import add_card, create_deck, create_user
from tests.support import CardsTestCase


class PickerCountTests(CardsTestCase):
    def test_collaborators_do_not_multiply_owner_card_counts(self):
        with self.app.app_context():
            owner = create_user('picker_owner', 'password12345')
            first = create_user('picker_first', 'password12345')
            second = create_user('picker_second', 'password12345')
            other = create_user('picker_other', 'password12345')
            owned = create_deck(owner.user_id, 'Owner deck')
            add_card(owned.deck_id, 'Owner question one', ['Answer'])
            add_card(owned.deck_id, 'Owner question two', ['Answer'])
            shared = create_deck(first.user_id, 'Collaborator deck')
            add_card(shared.deck_id, 'Shared question', ['Answer'])
            unrelated = create_deck(other.user_id, 'Unrelated deck', is_public=True)
            add_card(unrelated.deck_id, 'Hidden question', ['Answer'])
            db.session.add_all([
                DeckCollaborator(deck_id=owned.deck_id, user_id=first.user_id),
                DeckCollaborator(deck_id=owned.deck_id, user_id=second.user_id),
                DeckCollaborator(deck_id=shared.deck_id, user_id=owner.user_id),
            ])
            db.session.commit()
            db.session.expire_all()

            decks = routes._picker_decks(owner.user_id)
            counts = {deck.deck_id: deck.card_count for deck in decks}
            self.assertEqual(len(decks), 2)
            self.assertEqual(counts, {owned.deck_id: 2, shared.deck_id: 1})
            self.assertNotIn(unrelated.deck_id, counts)
            self.assertNotIn('cards', decks[0].__dict__)
