"""Return rate-limit headers with the same atomic Valkey call that counts a hit."""

import time

from flask import has_request_context, request
from limits.storage.redis import RedisStorage
from limits.strategies import FixedWindowRateLimiter
from limits.util import WindowStats

from .performance import current_sample


# Keep the same keys, costs and first-hit expiry as limits' fixed-window script.
# A denied request still counts and never extends the original window.
_COUNT_AND_TTL = """
local count = redis.call('INCRBY', KEYS[1], ARGV[2])
if count == tonumber(ARGV[2]) then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return {count, redis.call('TTL', KEYS[1])}
"""


class CardsFixedWindow(FixedWindowRateLimiter):
    def __init__(self, storage):
        super().__init__(storage)
        self.count_and_ttl = None
        if isinstance(storage, RedisStorage):
            self.count_and_ttl = storage.get_connection().register_script(_COUNT_AND_TTL)

    def hit(self, item, *identifiers, cost=1):
        if self.count_and_ttl is None or not has_request_context():
            return super().hit(item, *identifiers, cost=cost)

        # Always ask Valkey to make the decision, even for repeated hits.
        key = item.key_for(*identifiers)
        started = time.perf_counter()
        count, ttl = self.count_and_ttl(
            keys=[self.storage.prefixed_key(key)], args=[item.get_expiry(), cost],
        )
        # Include multiple independent limits without recording their identifiers.
        sample = current_sample()
        if sample is not None:
            sample.valkey = (sample.valkey or 0) + (time.perf_counter() - started) * 1000
        windows = request.environ.setdefault('cards.rate_windows', {})
        windows[key] = WindowStats(time.time() + max(ttl, 0), max(item.amount - count, 0))
        return count <= item.amount

    def get_window_stats(self, item, *identifiers):
        # Header snapshots belong only to this request and this exact budget.
        if has_request_context():
            window = request.environ.get('cards.rate_windows', {}).get(item.key_for(*identifiers))
            if window is not None:
                return window
        return super().get_window_stats(item, *identifiers)
