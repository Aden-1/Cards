# Cards security and functionality review

## December 11, 2026

The local changes through `4d8be58` address all twelve September findings.
The original review follows for context. Its line numbers refer to `4982369`.

The final Python run passed 178 tests on SQLite. The remaining PostgreSQL-only
test passed separately on PostgreSQL 18. Both Node test files, Ruff, and the
static asset audit passed.

| Area | Changes | Verification |
| --- | --- | --- |
| Access and privacy | Recheck deck permissions, honor unlisted links, block suspended quizzes, and filter private URLs from logs. | Permission, moderation, cache header, and error reporting tests |
| Sign-in | Reject reused authenticator and email codes, validate malformed inputs, and preserve the requested local destination. | Account tests, browser sign-in, and concurrent PostgreSQL requests |
| Quizzes | Save drafts before expiry, grade once, and show the scored selections after reload. | Controlled deadlines, simulated connection failures, concurrent submissions, and timed browser quizzes |
| Practice | Initialize the first card reliably, respect text entry, support keyboard matching, and separate study limits from editing. | Keyboard-only match, study shortcuts, mastery dashboard, and reorder checks in the browser |
| Offline access | Serve versioned assets and skip redirected navigation responses. | With the server stopped, a public deck reopened with working navigation. A private page showed the offline fallback. |
| Connections | Enforce PostgreSQL TLS modes and choose Redis certificate settings per connection. | Configuration tests and local PostgreSQL migrations |

### Package and secret checks

- The first development lock audit reported 46 advisories across nine packages.
  Both updated locks passed hash-checked audits. The clean Python 3.13 install
  passed dependency consistency and license checks for all 39 runtime packages.
  Unrelated pins were retained. The withdrawn development release of `build`
  was replaced.
- The locally hosted Bootstrap 5.3.9 files matched the
  [published checksums](https://getbootstrap.com/docs/5.3/getting-started/introduction/).
- Gitleaks reported twelve historical matches across two revisions of the same
  configuration tests. The current fixtures generate temporary keys. Historical
  commits were left intact.

### Release checks

1. Install the updated lockfile and run `python -m flask db upgrade` before
   serving traffic. The release command already runs the migrations for quiz
   recovery and authenticator replay protection.
2. Confirm production PostgreSQL uses a supported TLS mode and verify the
   certificates for any external Redis services. Check the hosting provider's
   URL logging policy separately.
3. Verify queue delivery and email in staging. The local run used disposable
   SQLite and PostgreSQL 18 databases. Live Redis, SMTP, Sentry, the hosted CI
   workflow, and production infrastructure were outside the runtime checks.

# September 2026 review of the original code

Reviewed commit: `4982369`, September 13, 2026 (America/New_York).

Twelve actionable findings are listed below. P1 means high priority; P2 means a concrete issue to fix in the normal development cycle. No application code was changed during this review.

## 1. [P1] Revoked deck access is bypassed by the review queue

**Security; authorization structure.** [cards/services/core.py:3428](../cards/services/core.py#L3428), [templates/review_queue.html:19](../templates/review_queue.html#L19).

`get_due_review_cards()` filters by the learner's progress and due date, but never checks current deck ownership, collaboration, or public visibility. The review template then renders the current question and accepted answers from the database. A learner who studied a public deck retains this read path after its owner makes it private; revoking a collaborator has the same underlying problem.

**Reproduced:** created public content, recorded another account's due progress, made the deck private, and replaced its question and answer. The former learner's `/review` response was HTTP 200 and contained both newly private values. `/view?deck_id=...` correctly withheld the same content. This exposes subsequent private edits, beyond material the learner previously saw.

**Fix:** apply a shared current-access predicate to progress queries before selecting/rendering rows. Recheck it on review submissions too. Test public-to-private transitions and collaborator removal. The structural issue is that route-specific access checks do not protect service queries used by other routes.

## 2. [P1] Study pages fail during their initial render

**Usability; script initialization.** [templates/view.html:227](../templates/view.html#L227), [templates/base.html:144](../templates/base.html#L144).

The inline study script immediately calls `displayCurrentCard()`, which calls `window.cardsApp.renderRichText()`. The shared script defining `cardsApp` uses `defer`, so it has not executed yet. The first prompt stays on “Loading…”. On a one-card deck, the interrupted initialization also leaves the Next button with the wrong label.

**Reproduced in the browser:** opened a populated study deck and observed “Loading…” after the page finished loading. The console reported `TypeError: Cannot read properties of undefined (reading 'renderRichText')` at `displayCurrentCard`.

**Fix:** initialize the study page after its shared dependency has executed, using an explicit initialization order or `DOMContentLoaded`. Add a browser check that the first question is visible immediately after navigation.

## 3. [P2] Automatic timed-quiz submission marks every answer incorrect

**Correctness; interaction design.** [templates/quiz.html:209](../templates/quiz.html#L209), [cards/services/core.py:3581](../cards/services/core.py#L3581).

The browser starts a full-duration countdown after the server has created the attempt, and submits when its local timer reaches zero. The server considers any arrival after `created_at + time_limit_seconds` timed out and forces every answer to be incorrect. Therefore the advertised automatic submission normally arrives too late to receive credit, even when all answers were entered before time expired. Background-tab timer throttling widens the discrepancy.

**Reproduced:** submitting the correct answer just 0.1 seconds beyond a five-minute deadline returned `score=0`, `total=1`, `timed_out=True`.

**Fix:** use a server-provided absolute deadline and define how answers entered before expiry are retained and scored. Persisting answers before expiry allows automatic finalization without accepting late edits. Avoid treating ordinary transport delay as evidence that every answer is wrong.

## 4. [P2] Authenticator codes can be reused for another login

**Security.** [cards/services/core.py:1379](../cards/services/core.py#L1379), [cards/routes.py:924](../cards/routes.py#L924).

`verify_totp_code()` accepts matching codes from the previous, current, or next time step, without recording consumption. A captured code remains usable for another sign-in within its accepted window, even after the legitimate login succeeds. Exploitation still requires the password; the defect weakens the second factor's replay protection.

**Reproduced:** two independent clients completed password authentication and then successfully logged in with the same six-digit authenticator code.

**Fix:** atomically record the accepted TOTP step per account and reject reuse. Ensure concurrent requests cannot both consume a step, while retaining the intended clock-skew tolerance.

## 5. [P2] Concurrent submissions consume one quiz attempt twice

**Structural transaction issue; result integrity.** [cards/services/core.py:3570](../cards/services/core.py#L3570), [cards/services/core.py:3648](../cards/services/core.py#L3648).

Scoring reads an attempt, inserts its result, and deletes the attempt without atomically claiming it. Two requests can both read the attempt before either deletion commits. Both report success and persist history, including potentially different scores for the same attempt. The ORM's warning about deleting zero rows does not roll back the second result.

**Reproduced:** synchronized two SQLite-backed calls to the scoring service immediately after the attempt read. Both succeeded and created separate `QuizResult` rows; the second deletion emitted a zero-matched-row warning.

**Fix:** claim the attempt atomically and make result creation part of that transaction. Use a cross-database strategy such as conditional deletion with returned data, and/or a unique result-to-attempt identity. Add a concurrent-submission regression check.

## 6. [P2] A network failure permanently locks quiz submission

**Usability; failure recovery.** [templates/quiz.html:142](../templates/quiz.html#L142), [templates/quiz.html:152](../templates/quiz.html#L152).

`submitQuiz()` sets `quizSubmitted=true` before fetching, but has no rejection handler. A failed connection or non-JSON response leaves it true, so subsequent clicks do nothing. JSON error responses reset the flag but display no explanation. Reloading the POST page risks losing answers or starting a new attempt.

**Reproduced with the actual script in a mocked JavaScript environment:** after a rejected fetch, a second submission made no request; `quizSubmitted` remained true and an unhandled rejection was emitted.

**Fix:** handle transport, HTTP, and parsing failures visibly, preserve selected answers, and restore retry controls. Also provide a way to retrieve the result if the server committed successfully but its response was lost.

## 7. [P2] Unlisted deck previews have a nonfunctional Study action

**Usability; sharing flow.** [templates/public_deck.html:106](../templates/public_deck.html#L106), [cards/routes.py:2192](../cards/routes.py#L2192).

The unlisted preview accepts the share token, but its Study link only includes `deck_id`. The study route accepts owners, collaborators, and public decks; it cannot authorize the unlisted recipient. A valid view-only link therefore offers a primary action that opens an empty study session.

**Reproduced:** an anonymous client could read the private deck through `/s/<token>`, but following the rendered Study URL returned a page without the question.

**Fix:** carry and validate the view capability through the study flow, including any subsequent data requests and revocation checks. Do not make the deck public to work around this.

## 8. [P2] Study shortcuts intercept text entry and control activation

**Usability; keyboard interaction.** [templates/view.html:200](../templates/view.html#L200).

The document-wide key handler handles A, D, Space, and arrow keys regardless of the focused element. These keys are prevented from reaching the search field and instead change the study session. Space on the answer card also reaches its own handler and the document handler, toggling the answer twice.

**Reproduced in the browser:** with the navigation search field focused, pressing D advanced to card two and Space revealed its answer, while the search input value stayed unchanged.

**Fix:** ignore editable fields and normal interactive controls in global shortcuts; prevent duplicate handling for events already processed by a focused control. Test real key presses rather than filling input values programmatically.

## 9. [P2] Matching cannot be played from the keyboard

**Design; accessibility.** [templates/match.html:557](../templates/match.html#L557), [templates/match.html:731](../templates/match.html#L731).

Question and answer tiles are plain `div` elements with click listeners. They have no focusability, button semantics, or keyboard handlers. Keyboard-only users cannot select the controls required to play; assistive technology exposes them as containers rather than actionable controls.

**Verified in the browser:** every rendered tile was a `DIV` with `tabIndex=-1` and no role. Inspected the matching layout at desktop and 390-pixel widths.

**Fix:** render semantic buttons, expose selection state, and preserve or deliberately move focus when the board rerenders after each selection. Verify a complete match using only the keyboard.

## 10. [P2] Normal study sessions hit the content-editing rate limit

**Design; operational usability.** [cards/config.py:26](../cards/config.py#L26), [cards/routes.py:4266](../cards/routes.py#L4266).

Mastery ratings and review ratings use the content-mutation policy of 120 requests per hour. One rating is one request, so a learner cannot finish even one pass through a supported 500-card deck within an hour. This is particularly restrictive for short-answer drills and repeated reviews. The budgets are per endpoint, but each individual study flow is still capped.

**Reproduced with defaults:** mastery requests 1 and 120 succeeded with redirects; request 121 returned HTTP 429 and `Retry-After: 3600` in the rapid test run.

**Fix:** give study interactions an independently sized policy based on legitimate study throughput and appropriate burst protection. Keep expensive editing/import limits separate and present any remaining throttling as an actionable in-page message.

## 11. [P2] Offline support does not serve its cached application assets

**Structural cache wiring; usability.** [static/service-worker.js:26](../static/service-worker.js#L26).

Installation caches CSS and JavaScript, but the fetch handler returns immediately for every non-navigation request. Cached HTML can therefore reopen offline while its required assets fail once the ordinary HTTP cache no longer holds them. The dedicated asset cache is never used for those requests. The prefetched asset URLs also omit the versions used by rendered pages.

**Verified by dispatching an asset request to the actual worker code:** a request for `/static/app.js?v=...` was not intercepted. This does not mean every offline visit fails: an intact browser HTTP cache can mask the defect.

**Fix:** explicitly serve appropriate same-origin static requests from the asset cache, align cache keys with versioned URLs, and version/update that cache during releases. Test offline page reopening after clearing ordinary HTTP cache while preserving service-worker caches.

## 12. [P2] The pinned dependency set fails the CI vulnerability gate

**Build reliability; dependency maintenance.** [requirements.in:11](../requirements.in#L11), [.github/workflows/ci.yml:90](../.github/workflows/ci.yml#L90).

The lockfile pins `cryptography==49.0.0`. A live audit returned `PYSEC-2026-3552` / `CVE-2026-69247`, with fix version 50.0.0, and exited unsuccessfully. CI runs this audit unconditionally, so the current dependency set fails that step.

The advisory concerns PKCS#7 decryption of attacker-supplied encrypted messages. The application imports Fernet and does not call the affected PKCS#7 functions; this review did not establish an exploitable application path for the advisory. Its confirmed impact here is the failing dependency gate. [Maintainer advisory](https://github.com/pyca/cryptography/security/advisories/GHSA-g6cj-pr64-35w5).

**Fix:** review and test the patched dependency, regenerate both hash-locked requirement files using the documented Python 3.13 workflow, and rerun the audit. Do not describe this finding as compromised application encryption.

## September validation and scope

- Existing suite on the project's Python 3.13 environment: **154 tests run; successful, with one PostgreSQL-only test skipped**. The suite also passed on the available Python 3.14 environment. The first exploratory invocation disabled local auto-migration and caused one environment-dependent test failure; the clean-environment reruns passed.
- Ruff: **passed**. Installed dependency consistency (`pip check`): **passed**.
- Live locked-runtime dependency audit: **one advisory**, assessed above against actual usage.
- Browser: isolated in-memory preview, initial study rendering, real search-field keyboard input, matching accessibility, desktop and narrow-screen layout.
- Additional isolated reproductions: private-content leakage, unlisted study authorization, timed scoring, TOTP replay, concurrent quiz scoring, default study throttling, quiz rejection handling, and service-worker asset routing.
- Reviewed application configuration, HTTP/security hooks, authentication/recovery, authorization, sharing, content and study services, model constraints, migration/test coverage, worker delivery, templates/scripts/styles, dependency locks, and CI/deployment configuration. Runtime checks used disposable data rather than the user's application database.
- No live PostgreSQL server, Redis worker, SMTP provider, or deployed production environment was exercised. Those integration paths remain outside the runtime verification performed here. This is a source and behavior review, not a guarantee that no other defects exist.

The most valuable structural changes are shared current-access filtering, atomic one-time state transitions, explicit frontend initialization, and complete failure handling. The findings do not require a framework rewrite or a broad cosmetic redesign.
