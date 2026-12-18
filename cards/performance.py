"""Bounded, process-local timings without URLs, identities or SQL text."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil
from threading import Lock
from time import perf_counter

from flask import has_request_context, request, request_finished, request_started
from sqlalchemy import event


@dataclass
class Sample:
    elapsed: float = 0
    queries: int = 0
    sql: float = 0
    valkey: float | None = None
    cache_hit: bool | None = None
    failed: bool = False


def current_sample():
    if has_request_context():
        return request.environ.get('cards.timing')


def _start(app, **kwargs):
    # Exclude monitoring itself and static transfers from page summaries.
    if request.endpoint and request.endpoint not in {'static', 'admin_performance'}:
        request.environ['cards.timing'] = Sample()
        request.environ['cards.start'] = perf_counter()


def _finish(app, response, **kwargs):
    sample = current_sample()
    if sample is not None:
        sample.elapsed = (perf_counter() - request.environ['cards.start']) * 1000
        sample.failed = response.status_code >= 500
        app.extensions['performance'].record(request.endpoint, sample)


def _before_sql(conn, cursor, statement, parameters, context, many):
    sample = current_sample()
    if sample is not None:
        sample.queries += 1
        context.cards_start = perf_counter()


def _after_sql(conn, cursor, statement, parameters, context, many):
    sample = current_sample()
    if sample is not None and hasattr(context, 'cards_start'):
        sample.sql += (perf_counter() - context.cards_start) * 1000


class Timings:
    def __init__(self):
        self.samples = defaultdict(lambda: deque(maxlen=200))
        self.lock = Lock()

    def record(self, endpoint, sample):
        # Flask endpoint names come from the route registry, never the URL.
        with self.lock:
            self.samples[endpoint].append(sample)

    def summary(self):
        with self.lock:
            snapshot = {name: list(items) for name, items in self.samples.items()}

        rows = []
        for name, items in snapshot.items():
            times = sorted(item.elapsed for item in items)
            count = len(items)
            hits = [item.cache_hit for item in items if item.cache_hit is not None]
            limits = [item.valkey for item in items if item.valkey is not None]
            rows.append(dict(
                endpoint=name, count=count,
                percentiles=[round(times[ceil(count * p / 100) - 1]) for p in (50, 95, 99)],
                slow=sum(t >= 750 for t in times), errors=sum(item.failed for item in items),
                queries=round(sum(item.queries for item in items) / count, 1),
                sql=round(sum(item.sql for item in items) / count),
                valkey=round(sum(limits) / len(limits)) if limits else None,
                cache=round(100 * sum(hits) / len(hits)) if hits else None,
            ))
        return sorted(rows, key=lambda row: row['percentiles'][1], reverse=True)


def install_timings(app, engine):
    app.extensions['performance'] = Timings()
    request_started.connect(_start, app)
    request_finished.connect(_finish, app)
    for pool in (engine, app.extensions.get('public_reads')):
        if pool is not None:
            event.listen(pool, 'before_cursor_execute', _before_sql)
            event.listen(pool, 'after_cursor_execute', _after_sql)
