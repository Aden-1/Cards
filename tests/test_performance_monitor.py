"""Authorization, bounded retention and data minimization for performance summaries."""

from tests.production_support import ProductionTestCase, cards_app, db, User
from cards.performance import Sample, Timings


class PerformanceTests(ProductionTestCase):
    def test_admin_only_and_no_request_values(self):
        path = '/admin/performance'
        self.assertNotEqual(self.client.get(path).status_code, 200)
        with cards_app.app.app_context():
            user = cards_app.create_user('timing_reader', 'password12345')
            uid = user.user_id
        self._login_session(uid)
        self.assertNotEqual(self.client.get(path).status_code, 200)
        self.client.get('/search?q=never-show-this-term')
        with cards_app.app.app_context():
            db.session.get(User, uid).role = 'admin'
            db.session.commit()
        page = self.client.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn('no-store', page.headers['Cache-Control'])
        self.assertNotIn(b'never-show-this-term', page.data)
        self.assertIn(b'Request performance', page.data)
        with cards_app.app.app_context():
            db.session.get(User, uid).auth_version += 1
            db.session.commit()
        self.assertNotEqual(self.client.get(path).status_code, 200)

    def test_rolling_window(self):
        store = Timings()
        for n in range(201):
            store.record('search', Sample(elapsed=n, queries=1, cache_hit=n % 2 == 0))
        row = store.summary()[0]
        self.assertEqual(row['count'], 200)
        self.assertEqual(row['percentiles'], [100, 190, 198])
        self.assertEqual(row['cache'], 50)
