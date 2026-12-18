"""Check Valkey accounting without contacting an external service."""

from unittest import TestCase, mock

from flask import Flask, request
from flask_limiter import Limiter
from limits import parse
from limits.storage.redis import RedisStorage

from cards.extensions import CardsFixedWindow


class RateWindowTests(TestCase):
    def test_headers_share_the_count_but_never_authorize_a_request(self):
        app = Flask(__name__)
        limiter = Limiter(key_func=lambda: 'guest', storage_uri='redis://localhost',
                          strategy='cards-fixed-window', headers_enabled=True, app=app)

        @app.get('/')
        @limiter.limit('1 per minute')
        def index():
            return 'ok'

        # Stub only the Redis network boundary. Flask-Limiter still evaluates both hits.
        connection = limiter.storage.get_connection()
        with mock.patch.object(connection, 'execute_command', side_effect=[[1, 60], [2, 59]]) as send:
            client = app.test_client()
            first, second = client.get('/'), client.get('/')
        self.assertEqual((first.status_code, second.status_code), (200, 429))
        self.assertEqual(first.headers['X-RateLimit-Remaining'], '0')
        self.assertIn('Retry-After', second.headers)
        self.assertEqual(send.call_count, 2)
        for call in send.call_args_list:
            self.assertEqual(call.args[0], 'EVALSHA')

    def test_request_and_key_isolation_and_storage_failure(self):
        app = Flask(__name__)
        storage = RedisStorage('redis://localhost')
        limiter = CardsFixedWindow(storage)
        item = parse('5 per minute')
        limiter.count_and_ttl = mock.Mock(side_effect=[[3, 60], [1, 59], ConnectionError()])
        with app.test_request_context():
            self.assertTrue(limiter.hit(item, 'first', cost=3))
            limiter.count_and_ttl.assert_called_once_with(
                keys=[storage.prefixed_key(item.key_for('first'))], args=[60, 3],
            )
            limiter.hit(item, 'second')
            self.assertEqual(limiter.get_window_stats(item, 'first').remaining, 2)
            self.assertEqual(limiter.get_window_stats(item, 'second').remaining, 4)
            with self.assertRaises(ConnectionError):
                limiter.hit(item, 'first')
        with app.test_request_context():
            self.assertNotIn('cards.rate_windows', request.environ)
