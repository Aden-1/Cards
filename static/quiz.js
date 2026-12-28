(function () {
  const config = window.quizConfig;
  if (!config) { return; }

  const PAGE_SIZE = 10;
  const draftKey = `cards-quiz-draft:${config.attemptToken}`;
  const deadlineMs = config.deadlineAt ? Date.parse(config.deadlineAt) : null;
  let currentPage = 0;
  let quizFinalized = false;
  let submissionPending = false;
  let expiryRequested = false;
  let savePending = false;
  let saveInFlight = false;
  let saveTimer = null;
  let quizTimer = null;

  function collectAnswers() {
    const answers = {};
    document.querySelectorAll('.quiz-question').forEach((question) => {
      const selected = [];
      question.querySelectorAll('.option-checkbox:checked').forEach((input) => selected.push(input.value));
      const typed = question.querySelector('.typed-answer');
      if (typed && typed.value.trim()) { selected.push(typed.value); }
      answers[question.dataset.questionId] = selected;
    });
    return answers;
  }

  function restoreAnswers(answers) {
    document.querySelectorAll('.quiz-question').forEach((question) => {
      const selected = answers[question.dataset.questionId] || [];
      question.querySelectorAll('.option-checkbox').forEach((input) => {
        input.checked = selected.includes(input.value);
      });
      const typed = question.querySelector('.typed-answer');
      if (typed) { typed.value = selected[0] || ''; }
    });
  }

  function quizQuestions() {
    return Array.from(document.querySelectorAll('.quiz-question'));
  }

  function renderPage() {
    const questions = quizQuestions();
    const totalPages = Math.max(1, Math.ceil(questions.length / PAGE_SIZE));
    currentPage = Math.min(Math.max(currentPage, 0), totalPages - 1);
    // Hide only other pages: every question and answer stays in the DOM.
    questions.forEach((question, index) => {
      question.hidden = Math.floor(index / PAGE_SIZE) !== currentPage;
    });
    const pager = document.getElementById('quizPager');
    const previous = document.getElementById('quizPrevPage');
    const next = document.getElementById('quizNextPage');
    const status = document.getElementById('quizPageStatus');
    if (!pager || !previous || !next || !status) { return; }
    pager.hidden = totalPages <= 1;
    previous.disabled = currentPage === 0;
    next.disabled = currentPage === totalPages - 1;
    status.textContent = `Page ${currentPage + 1} of ${totalPages}`;
  }

  function changePage(delta) {
    const questions = quizQuestions();
    const totalPages = Math.max(1, Math.ceil(questions.length / PAGE_SIZE));
    const targetPage = currentPage + delta;
    if (targetPage < 0 || targetPage >= totalPages) { return; }
    currentPage = targetPage;
    renderPage();
    const firstQuestion = questions[currentPage * PAGE_SIZE];
    if (!firstQuestion) { return; }
    // Move keyboard focus to the new page's first question; load stays unfocused.
    firstQuestion.tabIndex = -1;
    if (typeof firstQuestion.focus === 'function') {
      firstQuestion.focus({ preventScroll: true });
    }
    if (typeof firstQuestion.scrollIntoView === 'function') {
      firstQuestion.scrollIntoView({ block: 'start' });
    }
  }

  // Wire the bottom pager once so active attempts and results both navigate.
  function setupPager() {
    const previous = document.getElementById('quizPrevPage');
    const next = document.getElementById('quizNextPage');
    if (previous) { previous.addEventListener('click', () => changePage(-1)); }
    if (next) { next.addEventListener('click', () => changePage(1)); }
    renderPage();
  }

  function saveLocalDraft() {
    try { sessionStorage.setItem(draftKey, JSON.stringify(collectAnswers())); } catch (_error) {
      // Server-side saves remain available when session storage is disabled.
    }
  }

  function clearLocalDraft() {
    try { sessionStorage.removeItem(draftKey); } catch (_error) { /* No local draft. */ }
  }

  function showError(message) {
    const error = document.getElementById('quizError');
    error.textContent = message;
    error.hidden = false;
  }

  function clearError() {
    const error = document.getElementById('quizError');
    error.textContent = '';
    error.hidden = true;
  }

  function setSaveStatus(message) {
    document.getElementById('quizSaveStatus').textContent = message;
  }

  async function readJsonResponse(response) {
    let data;
    try {
      data = await response.json();
    } catch (_error) {
      throw new Error('The server response could not be read. Check your connection and retry.');
    }
    if (!response.ok || !data || !data.success) {
      const error = new Error((data && data.error) || 'The request failed. Check your connection and retry.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function disableAnswers() {
    document.querySelectorAll('.quiz-question input').forEach((input) => { input.disabled = true; });
  }

  function renderResult(data) {
    if (quizFinalized) { return; }
    quizFinalized = true;
    if (quizTimer) { window.clearInterval(quizTimer); }
    // A recovered result is already complete, even on a fresh page load.
    const timer = document.getElementById('quizTimer');
    if (timer) { timer.hidden = true; }
    if (data.scored_answers) { restoreAnswers(data.scored_answers); }
    if (saveTimer) { window.clearTimeout(saveTimer); }
    clearLocalDraft();
    clearError();
    setSaveStatus('Quiz complete.');
    // Keep the pager active so feedback on every page stays reachable.
    disableAnswers();
    const banner = document.createElement('div');
    banner.className = 'quiz-score-banner';
    banner.textContent = data.timed_out
      ? `Time is up — Your Score: ${data.score} / ${data.total}`
      : `Your Score: ${data.score} / ${data.total}`;
    document.getElementById('quizScore').replaceChildren(banner);
    data.results.forEach((item) => {
      const question = Array.from(document.querySelectorAll('.quiz-question')).find(
        (element) => element.dataset.questionId === String(item.id)
      );
      if (!question) { return; }
      const feedback = question.querySelector('.feedback');
      feedback.hidden = false;
      feedback.replaceChildren();
      const status = document.createElement('span');
      status.className = item.is_correct ? 'status-chip public' : 'status-chip danger';
      status.textContent = item.is_correct ? 'Correct' : 'Incorrect';
      feedback.appendChild(status);
      question.classList.add(item.is_correct ? 'correct' : 'incorrect');
      if (!item.is_correct) {
        const answer = document.createElement('span');
        answer.className = 'small-muted';
        window.cardsApp.renderRichText(answer, `Correct answers: ${item.correct_answers.join(', ')}`);
        feedback.append(document.createTextNode(' '), answer);
      }
      if (item.explanation) {
        const explanation = document.createElement('p');
        explanation.className = 'small-muted mb-0 mt-2';
        window.cardsApp.renderRichText(explanation, `Explanation: ${item.explanation}`);
        feedback.appendChild(explanation);
      }
    });
    document.getElementById('submitQuiz').hidden = true;
    document.getElementById('retryQuizSave').hidden = true;
    document.getElementById('retakeQuizForm').hidden = false;
    if (data.missed_question_ids.length) {
      document.getElementById('retryQuestionIds').value = data.missed_question_ids.join(',');
      document.getElementById('retryMissedQuizForm').hidden = false;
    }
  }

  async function recoverResult() {
    const separator = config.attemptUrl.includes('?') ? '&' : '?';
    const response = await fetch(`${config.attemptUrl}${separator}format=json`, { cache: 'no-store' });
    const state = await readJsonResponse(response);
    if (state.finalized && state.result) {
      renderResult(state.result);
      return true;
    }
    return false;
  }

  async function flushSaves() {
    if (saveInFlight || quizFinalized) { return; }
    while (savePending && !quizFinalized) {
      savePending = false;
      saveInFlight = true;
      const answers = collectAnswers();
      const body = JSON.stringify({ attempt_token: config.attemptToken, answers });
      setSaveStatus('Saving answers…');
      try {
        const response = await fetch(config.saveUrl, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.cardsCsrfToken },
          body,
          keepalive: document.visibilityState === 'hidden' && body.length < 60000,
        });
        const data = await readJsonResponse(response);
        // A late save response must not overwrite the final score status.
        if (quizFinalized) { return; }
        if (data.finalized && data.result) {
          renderResult(data.result);
        } else {
          clearError();
          document.getElementById('retryQuizSave').hidden = true;
          setSaveStatus('Answers saved.');
        }
      } catch (error) {
        if (error.status === 409) {
          expiryRequested = true;
          void submitQuiz();
        } else if (!quizFinalized) {
          showError(`Answers were not saved. ${error.message} Use “Retry saving answers” or submit before time runs out.`);
          document.getElementById('retryQuizSave').hidden = false;
          setSaveStatus('Answers not saved.');
        }
        break;
      } finally {
        saveInFlight = false;
      }
    }
  }

  function queueSave(immediate = false) {
    if (quizFinalized || expiryRequested) { return; }
    saveLocalDraft();
    savePending = true;
    if (saveTimer) { window.clearTimeout(saveTimer); }
    if (immediate) { void flushSaves(); }
    else { saveTimer = window.setTimeout(() => { void flushSaves(); }, 250); }
  }

  async function submitQuiz() {
    if (submissionPending || quizFinalized) { return; }
    submissionPending = true;
    const button = document.getElementById('submitQuiz');
    button.disabled = true;
    setSaveStatus('Submitting quiz…');
    clearError();
    try {
      const response = await fetch(config.scoreUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': window.cardsCsrfToken },
        body: JSON.stringify({ attempt_token: config.attemptToken, answers: collectAnswers() }),
      });
      renderResult(await readJsonResponse(response));
    } catch (error) {
      try {
        if (await recoverResult()) { return; }
      } catch (_recoveryError) {
        // The same submit button can retrieve a committed result on retry.
      }
      if (!quizFinalized) {
        showError(`The quiz result could not be confirmed. ${error.message} Retry submission; your answers remain here.`);
        setSaveStatus('Result not confirmed.');
        button.textContent = 'Retry submission';
      }
    } finally {
      submissionPending = false;
      if (!quizFinalized) { button.disabled = false; }
    }
  }

  function refreshTimer() {
    if (quizFinalized || deadlineMs === null) { return; }
    const secondsLeft = Math.max(0, Math.ceil((deadlineMs - Date.now()) / 1000));
    const minutes = Math.floor(secondsLeft / 60);
    const seconds = String(secondsLeft % 60).padStart(2, '0');
    document.getElementById('quizTimer').textContent = `Time remaining: ${minutes}:${seconds}`;
    if (secondsLeft === 0 && !expiryRequested) {
      expiryRequested = true;
      disableAnswers();
      setSaveStatus('Time is up. Scoring answers saved before the deadline…');
      if (quizTimer) { window.clearInterval(quizTimer); }
      void submitQuiz();
    }
  }

  function initialize() {
    if (window.location.pathname === '/quiz/start') {
      window.history.replaceState(null, '', config.attemptUrl);
    }
    let draft = null;
    try { draft = JSON.parse(sessionStorage.getItem(draftKey) || 'null'); } catch (_error) { /* Use server snapshot. */ }
    restoreAnswers(draft && typeof draft === 'object' && !Array.isArray(draft)
      ? draft : config.initialAnswers);
    // Set up paging before rendering a recovered result so its later pages stay reachable.
    setupPager();
    if (config.initialResult) {
      renderResult(config.initialResult);
      return;
    }
    document.querySelectorAll('.option-checkbox').forEach((input) => {
      input.addEventListener('change', () => queueSave(true));
    });
    document.querySelectorAll('.typed-answer').forEach((input) => {
      input.addEventListener('input', () => queueSave());
      input.addEventListener('blur', () => queueSave(true));
    });
    document.getElementById('submitQuiz').addEventListener('click', () => { void submitQuiz(); });
    document.getElementById('retryQuizSave').addEventListener('click', () => queueSave(true));
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden') { queueSave(true); }
      else { refreshTimer(); }
    });
    window.addEventListener('focus', refreshTimer);
    if (draft && JSON.stringify(draft) !== JSON.stringify(config.initialAnswers)) {
      queueSave(true);
    } else if (Object.keys(config.initialAnswers).length) {
      setSaveStatus('Answers saved.');
    }
    if (deadlineMs !== null) {
      refreshTimer();
      if (!expiryRequested) { quizTimer = window.setInterval(refreshTimer, 1000); }
    }
  }

  document.addEventListener('DOMContentLoaded', initialize, { once: true });
})();
