"""Mocked-only coverage for the shared password-reset queue client pool."""

import threading
import time
from unittest import mock

from cards.workers import jobs
from tests.support import CardsTestCase


class QueuePoolTests(CardsTestCase):
    def setUp(self):
        super().setUp()
        self.queue_url = 'rediss://user:secret@queue.example.test:6379/0'
        self.app.config.update(
            PASSWORD_RESET_QUEUE_URL=self.queue_url,
            PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS=2,
            PASSWORD_RESET_REDIS_OPTIONS={'ssl_cert_reqs': None},
            PASSWORD_RESET_EMAILS_ENABLED=True,
            PASSWORD_RESET_DELIVERY_TIMEOUT_SECONDS=10,
            PASSWORD_RESET_KEY_PREFIX='cards-password-reset',
        )

    def test_reuses_one_bounded_client_for_enqueue_and_claims(self):
        fake_client = mock.Mock()
        fake_client.exists.return_value = False
        fake_client.set.return_value = True
        with mock.patch.object(
            jobs.Redis, 'from_url', return_value=fake_client,
        ) as from_url, mock.patch.object(
            jobs, 'Queue', return_value=mock.sentinel.queue,
        ) as queue_class:
            with self.app.app_context():
                first = jobs._password_reset_redis()
                second = jobs._password_reset_redis()
                claim = jobs._claim_delivery('request-1')
                queue = jobs._password_reset_queue()

        self.assertIs(first, fake_client)
        self.assertIs(second, fake_client)
        self.assertEqual(claim, (fake_client, 'cards-password-reset:request-1'))
        self.assertIs(queue, mock.sentinel.queue)
        queue_class.assert_called_once_with(
            jobs.PASSWORD_RESET_QUEUE_NAME,
            connection=fake_client,
            serializer=jobs.JSONSerializer,
        )
        from_url.assert_called_once_with(
            self.queue_url,
            socket_connect_timeout=2,
            socket_timeout=2,
            max_connections=jobs.PASSWORD_RESET_REDIS_MAX_CONNECTIONS,
            ssl_cert_reqs=None,
        )
        self.assertGreater(jobs.PASSWORD_RESET_REDIS_MAX_CONNECTIONS, 0)
        fake_client.exists.assert_called_once_with('cards-password-reset:request-1:sent')
        fake_client.set.assert_called_once_with(
            'cards-password-reset:request-1:sending', '1', nx=True, ex=40,
        )
        fake_client.close.assert_not_called()

    def test_client_creation_is_thread_safe(self):
        fake_client = mock.Mock()
        results = []
        errors = []
        barrier = threading.Barrier(4)

        def create_client(*_args, **_kwargs):
            # Widen the race window so concurrent callers must wait on the cache lock.
            time.sleep(0.02)
            return fake_client

        def use_client():
            try:
                barrier.wait()
                with self.app.app_context():
                    results.append(jobs._password_reset_redis())
            except Exception as exc:  # pragma: no cover - assertion reports details
                errors.append(exc)

        with mock.patch.object(
            jobs.Redis, 'from_url', side_effect=create_client,
        ) as from_url:
            threads = [threading.Thread(target=use_client) for _ in range(4)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            from_url.assert_called_once()

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        self.assertTrue(all(client is fake_client for client in results))

    def test_rebuilds_client_after_fork_and_separates_apps(self):
        first_client = mock.Mock()
        second_client = mock.Mock()
        with mock.patch.object(
            jobs.Redis, 'from_url', side_effect=[first_client, second_client],
        ) as from_url:
            with self.app.app_context():
                with mock.patch.object(jobs.os, 'getpid', return_value=101):
                    self.assertIs(jobs._password_reset_redis(), first_client)
                with mock.patch.object(jobs.os, 'getpid', return_value=202):
                    self.assertIs(jobs._password_reset_redis(), second_client)
        self.assertEqual(from_url.call_count, 2)
        first_client.close.assert_called_once()
        second_client.close.assert_not_called()

        client_a, client_b = mock.Mock(), mock.Mock()

        class FakeApp:
            def __init__(self, url):
                self.config = {
                    'PASSWORD_RESET_QUEUE_URL': url,
                    'PASSWORD_RESET_QUEUE_TIMEOUT_SECONDS': 2,
                    'PASSWORD_RESET_REDIS_OPTIONS': {},
                }
                self.extensions = {}

        first_app = FakeApp('redis://first.example.test/0')
        second_app = FakeApp('redis://second.example.test/0')
        with mock.patch.object(
            jobs, '_application', side_effect=[first_app, second_app],
        ), mock.patch.object(
            jobs.Redis, 'from_url', side_effect=[client_a, client_b],
        ):
            self.assertIs(jobs._password_reset_redis(), client_a)
            self.assertIs(jobs._password_reset_redis(), client_b)

    def test_queue_health_pings_shared_client_without_closing_pool(self):
        fake_client = mock.Mock()
        with mock.patch.object(jobs.Redis, 'from_url', return_value=fake_client) as from_url:
            with self.app.app_context():
                jobs.verify_password_reset_queue()
                jobs.verify_password_reset_queue()
        self.assertEqual(fake_client.ping.call_count, 2)
        fake_client.close.assert_not_called()
        from_url.assert_called_once()

    def test_queue_health_failure_is_generic_and_keeps_shared_client(self):
        fake_client = mock.Mock()
        fake_client.ping.side_effect = ConnectionError(
            'failed redis://user:secret@queue.example.test:6379/0',
        )
        with mock.patch.object(jobs.Redis, 'from_url', return_value=fake_client):
            with self.app.app_context():
                with self.assertRaises(RuntimeError) as caught:
                    jobs.verify_password_reset_queue()
        self.assertEqual(str(caught.exception), 'Password-reset queue is unavailable.')
        self.assertNotIn('secret', str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)
        fake_client.close.assert_not_called()

    def test_missing_url_and_factory_errors_do_not_leak_credentials(self):
        self.app.config['PASSWORD_RESET_QUEUE_URL'] = None
        with mock.patch.object(jobs.Redis, 'from_url') as from_url:
            with self.app.app_context():
                self.assertIsNone(jobs._password_reset_redis())
        from_url.assert_not_called()

        self.app.config['PASSWORD_RESET_QUEUE_URL'] = self.queue_url
        self.app.config['PASSWORD_RESET_REDIS_OPTIONS'] = {
            'ssl_cert_reqs': None,
            'max_connections': 3,
        }
        with mock.patch.object(
            jobs.Redis, 'from_url',
            side_effect=RuntimeError('cannot connect to redis://user:secret@queue.example.test'),
        ) as from_url:
            with self.app.app_context():
                with self.assertRaises(jobs.PasswordResetDeliveryError) as caught:
                    jobs._password_reset_redis()
                with self.assertRaises(RuntimeError) as health_error:
                    jobs.verify_password_reset_queue()
        self.assertEqual(str(caught.exception), 'QueueConfigurationUnavailable')
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(str(health_error.exception), 'Password-reset queue is unavailable.')
        self.assertIsNone(health_error.exception.__cause__)
        self.assertNotIn('secret', str(caught.exception) + str(health_error.exception))
        self.assertEqual(from_url.call_count, 2)
        kwargs = from_url.call_args.kwargs
        self.assertEqual(kwargs['max_connections'], 3)
        self.assertEqual(kwargs['socket_connect_timeout'], 2)
        self.assertEqual(kwargs['socket_timeout'], 2)
        self.assertEqual(kwargs['ssl_cert_reqs'], None)
