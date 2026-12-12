# Quiz attempt lifecycle

## Contract

Starting a quiz creates a server-owned attempt with a randomly generated token,
an immutable answer key, browser-safe question snapshot, creation time, and an
absolute UTC deadline for timed quizzes. The browser displays that deadline and
rechecks it when a background tab resumes. The server clock decides whether a
request was received before expiry; client timestamps are never accepted.

The browser saves a full answer snapshot when choices change and after typed
input settles or loses focus. `POST /quiz/answers` accepts a bounded snapshot
only for the attempt owner, before the deadline, and while the attempt is open.
Its conditional database update serializes with finalization. A save that
crosses the deadline before its final server time check is rolled back. The most recently committed
pre-expiry snapshot remains available after expiry.

`POST /score_quiz` conditionally claims an open attempt and writes its one final
result in the same transaction. A request received before the deadline scores
its submitted snapshot. A request received at or after the deadline scores the
last accepted saved snapshot and ignores its submitted answers. The result and
history row, when applicable, commit together. A unique attempt token on the
history row provides another guard against duplicate history. Concurrent
submissions return the same committed result; a failed transaction releases
the claim for retry.

The attempt token must also be present in the current browser session. The
service checks the signed-in owner, or the anonymous session identifier for a
guest. Both mutation routes require CSRF protection. `GET
/quiz/attempt/<token>` restores a quiz after navigation or reload, and its
`?format=json` response reports saved answers and any final result. If a score
response is lost after commit, the browser reads this endpoint, then retries
the same token if recovery itself fails. A retry cannot create another score.
Attempt pages and responses use `Cache-Control: no-store, private`.

The browser keeps a same-session local draft for recoverable save failures,
shows errors in an alert, and leaves the submit and save retry controls usable.
Once finalization succeeds, it clears the draft and disables answer inputs.
Attempts are retained only for `QUIZ_ATTEMPT_MAX_AGE_SECONDS`; cleanup can be
run with the existing `cleanup-quiz-attempts` command.

## Deployment

Run `python -m flask db upgrade` before serving the updated application. The
`20260917010000` migration adds the deadline, question and answer snapshots,
finalization fields, and the unique history token index. Existing timed
attempts receive a deadline based on their original creation time during an
online migration. Existing
attempts lack a browser-safe question snapshot, so they cannot be resumed as
pages, but their original token can still be submitted by a browser that kept
the original page until the usual attempt age limit expires. New attempts have
full reload and result recovery support.

The finalization claim uses a conditional `UPDATE` and a single transaction on
both SQLite and PostgreSQL. SQLite serializes writers; PostgreSQL rechecks the
condition after waiting for a row lock. Use a live PostgreSQL migration and
concurrency smoke run in the deployment environment before release.

## Validation

`tests/test_quiz_lifecycle.py` covers controlled deadlines, delayed arrival,
late edits, manual submission, rollback, owner and session isolation, CSRF,
route recovery, and synchronized differing submissions on SQLite.
`node tests/quiz_frontend.test.js` exercises the shipped browser script with
controlled transport and clock behavior, including double-clicks, response
loss, malformed JSON, HTTP errors, failed saves, and background expiry.
