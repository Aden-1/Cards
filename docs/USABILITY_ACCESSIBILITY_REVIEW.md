# Cards usability and accessibility review

12 December 2026 · Local Chrome · Cards through commit `cd44431`

## What to fix next

Prioritize recovery from interrupted saves. A learner who loses their session can still see their work but receives “Invalid request.” Signing back in through the same tab can cost them the draft. Next, fix browser history after a failed search and make errors available long enough to read.

## Results at a glance

| Check | Result |
| --- | --- |
| Initial accessibility scan | 43 flagged element instances across seven rules and 96 page configurations. These include repeated instances across themes and sizes. |
| Expanded retest | Zero axe violations in 128 configurations across 32 page states. Both light and dark themes were checked at 1440 × 900 and 320 × 740 CSS pixels. |
| Dynamic states | No axe violations in the open feedback dialog, expanded deck editor, expanded quiz editor with static choices, active quiz and scored quiz. |
| Mobile stress test | A 120-character unbroken title, 140-character prompt body and 120-character answer caused horizontal overflow on six pages. All six fit at 320 pixels after the fix. Search fit throughout. |
| Regression tests | 229 Python tests passed, one optional PostgreSQL smoke test skipped. Both JavaScript suites passed. The final draft and shortcut changes also passed 34 focused Python tests. |

## Fixed locally

| Area | What changed and how it was checked | Commit |
| --- | --- | --- |
| Contact | The first link opened an empty email recipient even though the footer worked. Both now use the help inbox. A regression test checks for blank mail links. | c9c998a |
| Keyboard and forms | Added a skip link and stronger focus rings. Kept the mobile header visible while focused. Associated editor fields, repeated quiz options, search fields and admin filters with names. Made the audit log horizontally keyboard-scrollable. Verified Tab then Enter reaches main content. | 02b985e |
| Practice | Named the progress bar and deck selectors, exposed both answer toggles’ expanded state, scoped announcements to changing content and grouped quiz choices with the question. Tested keyboard reveal and hide. | 11ecc8f |
| Reorder game | Keyboard movement used to leave focus on the document body. It now follows the card, announces its position and includes visible text on incorrect rows. | 04caf4e |
| Background saves | Restored focus after replacing form content. A reminder save previously left focus on the body. Chrome now reports the replacement button as focused. | 528f284 |
| Deck editing | Added Move up and Move down alongside dragging. Tested Enter, persisted order, focus after moving to the end and preservation of another unfinished card. | f83179a |
| Visual contrast | Darkened light-theme status text and control boundaries. Rating buttons now use filled and outlined stars. Verified three filled stars and two outlines after saving a rating of three. | daf7ee2 |
| Narrow layouts | Long strings now wrap on Dashboard, Edit, public deck details, Study, Match and Reorder. The largest overflow was 834 CSS pixels on Study. | 927932a |
| Drafts | Quiz edits now trigger the same leave-page warning as deck edits. Tested both editors’ unload handlers. Browser policies can suppress prompts, especially on mobile. | 0695d8c |
| Keyboard shortcuts | A/D shortcuts can be disabled on this device. Verified the preference survives reload, D stops moving cards and Right Arrow still works. | cd44431 |

## Open issues by effort

Impact and implementation effort are separate. The estimates assume one developer with the existing test fixtures and include regression testing.

### Hard · High impact · Recover interrupted edits safely

**Observed in Chrome.** Sign in, enter a question and answer in Edit, expire the session in a test browser and click Add Card. The page retains the question and displays “Invalid request.” The user cannot tell whether it was saved or how to resume.

**Recommended work, 2–4 days.** Distinguish session expiry from input errors. Keep drafts in memory during sign-in, verify the same account returned and refresh permissions and tokens. For a request interrupted after submission, check whether it committed before offering another save. Never auto-replay a creation, delete or rating. Do not persist passwords, recovery codes or private share tokens. Test a lost response after commit, a revoked collaborator and a different user signing in on the same device. The lost-response and account-switch cases are proposed tests, not reproduced data loss.

### Medium · High impact · Keep search results and history consistent

**Observed in Chrome.** Search for Biology, then Geography. Interrupt only the request for Biology and press Back. The URL says Biology while the search field and results still show Geography. The error disappears, leaving an incorrect link to copy.

**Recommended work, 4–8 hours.** Track the last successfully rendered URL, handle failed history navigation without adding duplicate entries and prevent stale requests from winning. Test offline Back, rapid Back/Forward, retries, filters and unsaved editor navigation. The URL, search field, displayed results and page title must agree.

### Medium · High impact · Make failures available until resolved

**Observed in Chrome and code.** Interrupt a background request. The current toast begins fading after 2.4 seconds and is gone about 260 ms later. On busy screens a user may miss the reason or need more time to read it. The saved-state feedback is especially important when a request fails after a button was disabled.

**Recommended work, 4–8 hours.** Keep actionable errors beside the relevant form, associate field errors with their inputs and provide an accessible retry or dismiss action appropriate to the operation. Keep brief success notifications. Test several failures in sequence, keyboard-only dismissal and an error while a dialog is open.

### Medium · Moderate impact · Make timed recovery more flexible

**Found in code.** Select Timed Recovery in Match, miss a pair and reach recovery. The selected mode gives eight seconds per recovery question and then advances. Other strategies are available. A learner using switch access or reading long answers may need timed recovery with a longer interval.

**Recommended work, 1–2 days.** Offer an extended interval and an untimed recovery option before play. Announce the transition and expiry without speaking every tick. Test background tabs, focus mode, long answers and a round ending during keyboard selection.

### Hard · Verification gap · Test real assistive technology and devices

**Unverified, not a confirmed failure.** Dynamic math, shuffled answers, timed activities, modal focus, virtual keyboards and recovery after an interruption need real device and screen reader checks. Automated scans cannot determine whether each update is understandable or announced once.

**Recommended work, 2–3 days for the test pass.** Run keyboard-only and NVDA with Windows Chrome or Firefox, TalkBack with Android Chrome and VoiceOver with iOS Safari. Complete sign-up, creation, editing, sharing, study, quiz scoring and account recovery. Include OS high contrast, 200% text size, 400% browser zoom and landscape orientation. Record speech order, lost focus, clipped controls and touch conflicts. Budget remediation separately based on results.

## Scope and limits

The test site used temporary SQLite data, anonymous and signed-in sessions, and an administrator fixture. Chrome ran locally with reduced motion, an emulated Android viewport and desktop profiles. No production data, real email delivery or account deletion was used.

- Public coverage included Home, Login, Register, Forgot password, Search, the deck library, a public deck, a public quiz, Privacy, Terms and Contact.
- Account and creation coverage included Dashboard, Account, Collections, Saved Decks, Saved Quizzes, both editors and the review queue.
- Learning coverage included Study and Quiz pickers, active Study, Mastery, Match, Reorder and deck quiz setup.
- Administration covered users, featured decks, feedback, audit log and both moderation queues.

The automated review used axe-core 4.10.3 with WCAG A/AA tags through 2.2 and best-practice rules. Some checks remained inconclusive, particularly contrast where gradients and translucent surfaces overlap. The counts above are automated findings. They do not certify WCAG conformance. Empty lists, test fixtures and one browser engine cannot represent every account, error condition or device. The final two behavior changes received targeted rescans of the dashboard, editors and Study.
