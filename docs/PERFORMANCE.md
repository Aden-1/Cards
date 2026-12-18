# Cards performance checks

## Reading the dashboard

Administrators can open `/admin/performance`. Each process keeps its latest 200
requests per endpoint in memory. Restarting the process clears its samples.
The dashboard stores timing and count data only. It excludes static requests
and the dashboard itself. Session and role checks run on each visit.

The p95 column shows the time by which 95% of sampled requests finished
preparing a response. Slow counts requests taking at least 750 ms. SQL time
excludes connection setup. Valkey time covers the rate limiter. The cache
percentage tracks homepage selection hits. Compare the same endpoints with
similar traffic volumes. Small samples make p99 especially noisy.

Compare these figures with Heroku router times and browser timings separately.
Time waiting for an available worker and time transferring the page to the
browser fall outside the dashboard measurement.

## Local signed-in checks

These measurements used a disposable PostgreSQL 18 database on loopback, a
local rate limiter and Flask's test client. The learner signed in through the
login form with CSRF protection. The fixture included six owned decks, 20
cards in the selected deck and the world geography samples. Each figure is
the median of the last three of four runs. Before and after refer to the
signed-in query changes. Counts include the account check.

| Action | SQL before | SQL after | Before (ms) | After (ms) |
| --- | ---: | ---: | ---: | ---: |
| Dashboard | 5 | 4 | 6.2 | 6.1 |
| Statistics | 5 | 2 | 4.0 | 3.2 |
| Mastery | 11 | 8 | 12.8 | 10.4 |
| Match | 7 | 5 | 8.4 | 7.1 |
| Editor | 11 | 6 | 13.3 | 7.6 |
| Star a card | 5 | 3 | 4.8 | 3.5 |
| Save a public deck | 4 | 3 | 3.8 | 3.0 |
| Start a quiz | 19 | 13 | 20.0 | 14.0 |
| Score a quiz | 5 | 5 | 4.8 | 4.4 |
| Study | 6 | 6 | 8.5 | 8.4 |
| Search | 2 | 2 | 7.1 | 7.3 |
| Account | 1 | 1 | 2.1 | 1.9 |
| Create a deck | 5 | 5 | 4.6 | 3.9 |
| Edit a deck | 6 | 6 | 5.9 | 4.9 |

Run `python -m unittest tests.test_access_performance tests.test_performance_monitor`
for the repeatable local query and access checks. Actual production times depend
on network round trips, connection reuse, data volume and concurrent requests.

## Public practice and preview requests

These local measurements compare revision `af490b6` with `2ac5af8`. Both ran
against the same disposable PostgreSQL 18 database and the water cycle sample
deck and quiz. A loopback relay delayed each client write to PostgreSQL by
67 ms to approximate the extra time observed for one database round trip.
This accounts for connection checks and transaction commands as well as SQL.
Each median covers four requests after warming up each page. The times
exclude the browser and public internet.

| Guest page | Before (ms) | After (ms) | SELECTs before | SELECTs after |
| --- | ---: | ---: | ---: | ---: |
| Flashcards | 411 | 142 | 3 | 2 |
| Match | 343 | 140 | 2 | 2 |
| Deck preview | 208.5 | 140 | 3 | 2 |
| Quiz preview | 208.5 | 140.5 | 3 | 2 |

Guest practice uses the existing read-only pool. Match saves time because
it avoids the ordinary connection check and transaction setup and teardown.
Flashcards also fetch navigation with the deck. Preview pages fetch ratings
with the content metadata. The second query checks publication again before
returning the cards or questions.

The short loopback test without injected delay showed no consistent
improvement. To verify the effect after a release, compare the same guest
URLs in Heroku router logs. Compare signed-in measurements separately.

## Burst test

Each level ran three bursts after warmup, with one request per visitor per
burst. Four Flask test-client threads served a mix of guest homepage visits
and signed-in search, dashboard, statistics and public study requests. Each
signed-in visitor had a separate synthetic session. The queue clock started
when each burst was submitted. Active time began when a thread was available.

| Visitors | Median incl. queue (ms) | p95 incl. queue (ms) | Active p95 (ms) | Requests/s | Non-200 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 22 | 43 | 29 | 143 | 0 |
| 10 | 39 | 61 | 34 | 165 | 0 |
| 25 | 79 | 137 | 35 | 176 | 0 |
| 50 | 157 | 297 | 41 | 163 | 0 |
| 100 | 319 | 616 | 41 | 157 | 0 |

Peak simultaneous database checkouts reached four. The Python process used
about 1.0 to 1.2 CPU cores and reported a peak working set of 127 MiB including
setup. This excludes the PostgreSQL server. The test simulated queuing in
one process and omitted the public network, Gunicorn, hosted Valkey and
Heroku resource limits. These figures cannot establish a production user limit.

## Mobile and offline checks

Chrome used Pixel 7 emulation, 4x CPU slowdown, 100 ms latency, 200 KB/s
download and fresh browser contexts against a warm local server. Across
three measured visits, median first and largest contentful paints moved
from 792 to 780 ms and load from 816 to 808 ms. The timing difference is
small enough to be noise. Combined homepage transfer for app.css and app.js
fell from 22,321 to 18,288 bytes. Both Bootstrap files stayed intact.

Mobile navigation, flashcards and quiz launch worked in emulation. A separate
desktop Chrome check signed in, opened the editor and study modes, starred a
card and reloaded it. Cache Storage held the versioned practice script and
excluded the private study page. After logout the private URL returned 404.
Physical Android performance still needs measurement.

## PostgreSQL query plans

With 50,000 ratings per table spread across 950 synthetic raters, counting
and averaging 25 ratings for one item required a sequential scan of 319
blocks. Adding an index on each content ID reduced this to 27 blocks.
The median of five warm EXPLAIN ANALYZE runs fell from 2.42 to 0.04 ms for
decks and 3.54 to 0.05 ms for quizzes. A selective full-text lookup used the
existing GIN index. A smaller set of 25 distinct raters already used the
primary key efficiently, so small libraries may see little change.

Migration `20261212070000` adds the two indexes. The release command runs
the upgrade automatically. Standard index creation can briefly delay rating
writes. Rolling back removes only the indexes. Both directions were tested
with existing ratings on the disposable database.
