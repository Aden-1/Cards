(function () {
  const root = document.documentElement;
  const appConfig = window.cardsConfig || {};
  const isAuthenticated = Boolean(appConfig.isAuthenticated);
  const userTheme = typeof appConfig.userTheme === 'string' ? appConfig.userTheme : '';
  const studyReminder = appConfig.studyReminder || {};
  let savedTheme = '';
  try {
    savedTheme = localStorage.getItem('cards-theme') || '';
  } catch (error) {
    // Some mobile privacy modes disable local storage. The page still works
    // with the default theme in that case.
  }
  const initialTheme = isAuthenticated
    ? (userTheme || 'dark')
    : (savedTheme || 'light');
  root.setAttribute('data-theme', initialTheme);

  function updateThemeButton(theme) {
    const btn = document.getElementById('themeToggle');
    if (!btn) {
      return;
    }
    btn.textContent = theme === 'dark' ? 'Light Mode' : 'Dark Mode';
    btn.setAttribute('aria-label', theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode');
  }

  async function applyTheme(theme) {
    root.setAttribute('data-theme', theme);
    if (isAuthenticated) {
      try {
        await fetch('/theme', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': window.cardsCsrfToken
          },
          body: JSON.stringify({ theme })
        });
      } catch (error) {
        // Keep the UI responsive even if saving the preference fails.
      }
    } else {
      try {
        localStorage.setItem('cards-theme', theme);
      } catch (error) {
        // The theme remains applied for this session if storage is unavailable.
      }
    }
    updateThemeButton(theme);
  }

  const mathSymbols = Object.freeze({
    alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', theta: 'θ', lambda: 'λ',
    mu: 'μ', pi: 'π', sigma: 'σ', phi: 'φ', omega: 'ω', Delta: 'Δ',
    Sigma: 'Σ', Omega: 'Ω', times: '×', cdot: '·', pm: '±', le: '≤',
    ge: '≥', ne: '≠', approx: '≈', infty: '∞', sum: '∑', int: '∫',
    rightarrow: '→', leftarrow: '←'
  });

  function groupedMath(source, start) {
    if (source[start] !== '{') {
      return { value: source[start] || '', next: Math.min(source.length, start + 1) };
    }
    let depth = 1;
    for (let index = start + 1; index < source.length; index += 1) {
      if (source[index] === '{') { depth += 1; }
      if (source[index] === '}') { depth -= 1; }
      if (depth === 0) {
        return { value: source.slice(start + 1, index), next: index + 1 };
      }
    }
    return { value: source.slice(start + 1), next: source.length };
  }

  function appendMath(parent, source) {
    let index = 0;
    while (index < source.length) {
      const character = source[index];
      if (character === '\\') {
        const commandMatch = source.slice(index + 1).match(/^[A-Za-z]+/);
        if (!commandMatch) {
          parent.append(document.createTextNode(source[index + 1] || '\\'));
          index += source[index + 1] ? 2 : 1;
          continue;
        }
        const command = commandMatch[0];
        index += command.length + 1;
        if (command === 'frac') {
          const numerator = groupedMath(source, index);
          const denominator = groupedMath(source, numerator.next);
          const fraction = document.createElement('span');
          fraction.className = 'math-fraction';
          const top = document.createElement('span');
          top.className = 'math-numerator';
          appendMath(top, numerator.value);
          const bottom = document.createElement('span');
          bottom.className = 'math-denominator';
          appendMath(bottom, denominator.value);
          fraction.append(top, bottom);
          parent.append(fraction);
          index = denominator.next;
          continue;
        }
        if (command === 'sqrt') {
          const radicand = groupedMath(source, index);
          const squareRoot = document.createElement('span');
          squareRoot.className = 'math-square-root';
          squareRoot.append(document.createTextNode('√'));
          const value = document.createElement('span');
          value.className = 'math-radicand';
          appendMath(value, radicand.value);
          squareRoot.append(value);
          parent.append(squareRoot);
          index = radicand.next;
          continue;
        }
        parent.append(document.createTextNode(mathSymbols[command] || command));
        continue;
      }
      if (character === '^' || character === '_') {
        const value = groupedMath(source, index + 1);
        const script = document.createElement(character === '^' ? 'sup' : 'sub');
        appendMath(script, value.value);
        parent.append(script);
        index = value.next;
        continue;
      }
      if (character === '{' || character === '}') {
        index += 1;
        continue;
      }
      parent.append(document.createTextNode(character));
      index += 1;
    }
  }

  // Reuse format markers across all cards.
  const markers = [
    { token: '$$', tag: 'math', display: true },
    { token: '**', tag: 'strong' },
    { token: '`', tag: 'code' },
    { token: '$', tag: 'math', display: false },
    { token: '*', tag: 'em' }
  ];

  function richTextFragment(value) {
    const source = String(value ?? '');
    const fragment = document.createDocumentFragment();
    let index = 0;
    while (index < source.length) {
      const marker = markers.find((candidate) => source.startsWith(candidate.token, index));
      if (marker) {
        const end = source.indexOf(marker.token, index + marker.token.length);
        if (end > index + marker.token.length) {
          const content = source.slice(index + marker.token.length, end);
          const element = document.createElement(marker.tag === 'math' ? 'span' : marker.tag);
          if (marker.tag === 'math') {
            element.className = `math-expression${marker.display ? ' display' : ''}`;
            element.setAttribute('role', 'math');
            element.setAttribute('aria-label', content);
            appendMath(element, content);
          } else {
            element.textContent = content;
          }
          fragment.append(element);
          index = end + marker.token.length;
          continue;
        }
      }
      if (source[index] === '\n') {
        fragment.append(document.createElement('br'));
      } else {
        // Append a whole run of ordinary characters instead of one node per letter.
        const start = index++;
        while (index < source.length && !'$*`\n'.includes(source[index])) index++;
        fragment.append(document.createTextNode(source.slice(start, index)));
        continue;
      }
      index += 1;
    }
    return fragment;
  }

  function renderRichText(element, value) {
    if (!element) { return; }
    element.replaceChildren(richTextFragment(value));
    element.classList.add('rich-text');
  }

  function enhanceRichText(container = document) {
    container.querySelectorAll('[data-rich-text]').forEach((element) => {
      if (element.dataset.richRendered === 'true') { return; }
      const value = element.textContent;
      // Plain server-rendered text is already safe and needs no DOM rewrite.
      if (/[$*`\n]/.test(value)) renderRichText(element, value);
      else element.classList.add('rich-text');
      element.dataset.richRendered = 'true';
    });
  }

  window.cardsApp = {
    enhanceRichText,
    renderRichText,
    showToast(message, level) {
      const toast = document.createElement('div');
      toast.className = `feedback-message ${level === 'error' ? 'error' : 'success'}`;
      toast.textContent = message;
      document.body.appendChild(toast);
      setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transition = 'opacity 260ms ease';
        setTimeout(() => toast.remove(), 260);
      }, 2400);
    }
  };

  // Small interactions only need the confirmed state, not another HTML page.
  function showCommunityResult(form, result) {
    if (form.dataset.ajax === 'bookmark') {
      const button = form.querySelector('button');
      form.dataset.saved = String(result.saved);
      if (form.classList.contains('bookmark-form')) {
        button.classList.toggle('is-bookmarked', result.saved);
        button.title = result.saved ? 'Remove this deck from your bookmarks' : 'Bookmark this deck';
        button.setAttribute('aria-label', button.title);
      } else {
        button.textContent = result.saved ? 'Remove Save' : 'Save Quiz';
      }
      return;
    }
    const count = result.count + (result.count === 1 ? ' rating' : ' ratings');
    const average = result.average.toFixed(1);
    const summary = document.querySelector('.deck-rating-summary');
    if (summary) {
      summary.querySelector('strong').textContent = average + ' / 5';
      const total = summary.querySelector('.small-muted') || document.createElement('span');
      total.className = 'small-muted';
      total.textContent = '(' + count + ')';
      summary.append(total);
      form.querySelectorAll('[name="rating"]').forEach(button => {
        button.classList.toggle('is-selected', Number(button.value) <= result.rating);
        button.setAttribute('aria-pressed', String(Number(button.value) === result.rating));
      });
    } else {
      document.querySelector('[data-quiz-rating]').textContent = average + ' average from ' + count;
    }
    window.cardsApp.showToast('Rating saved.', 'success');
  }

  // Delegation also works for forms inserted by a search or editor update.
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (event.defaultPrevented || !form.hasAttribute('data-ajax')) return;
    event.preventDefault();
    if (form.hasAttribute('aria-busy')) return;
    const data = new FormData(form);
    const button = event.submitter;
    if (button?.name) data.append(button.name, button.value);
    if (form.dataset.ajax === 'bookmark') data.set('saved', String(form.dataset.saved !== 'true'));
    // A field named "action" can shadow form.action, so read the HTML attribute.
    const url = new URL(form.getAttribute('action') || location.href, location.href);
    if (url.origin !== location.origin) return;
    const controls = [...form.querySelectorAll('button:enabled, input[type=submit]:enabled')];
    form.setAttribute('aria-busy', 'true');
    controls.forEach(control => { control.disabled = true; });
    try {
      const response = await fetch(url, {
        method: 'POST', body: data, mode: 'same-origin',
        headers: {'X-CSRFToken': window.cardsCsrfToken, Accept: 'application/json'}
      });
      if (!response.headers.get('content-type')?.includes('application/json')) {
        throw new Error('Could not confirm the change. Check your sign-in.');
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.error?.message || result.error || 'Unable to save.');
      showCommunityResult(form, result);
    } catch (error) {
      window.cardsApp.showToast(error.message, 'error');
    } finally {
      controls.forEach(control => { control.disabled = false; });
      form.removeAttribute('aria-busy');
    }
  });

  function setupFeedback() {
    // Keep the original timestamp as a fallback for browsers without Intl.
    document.querySelectorAll('.feedback-entry time').forEach(function (time) {
      time.textContent = new Date(time.dateTime).toLocaleString();
    });

    const launcher = document.getElementById('feedbackLauncher');
    const dialog = document.getElementById('feedbackDialog');
    if (!launcher || !dialog) return;
    const form = document.getElementById('feedbackForm');
    const message = document.getElementById('feedbackText');
    const count = document.getElementById('feedbackCount');
    const page = document.getElementById('feedbackPage');
    const error = document.getElementById('feedbackError');
    const submit = form.querySelector('button[type="submit"]');
    const thanks = document.getElementById('feedbackThanks');
    const done = thanks.querySelector('button');

    // A native dialog handles Escape and keyboard focus without leaving a quiz.
    launcher.hidden = false;
    launcher.addEventListener('click', () => dialog.showModal());
    dialog.querySelector('.feedback-close').addEventListener('click', () => dialog.close());
    done.addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', function () {
      thanks.hidden = true;
      form.hidden = false;
      launcher.focus({ preventScroll: true });
    });
    message.addEventListener('input', function () {
      count.textContent = message.value.length;
      error.hidden = true;
    });

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (submit.disabled) return;
      const body = { message: message.value.trim() };
      if (!body.message) {
        error.textContent = 'Write a message before sending.';
        error.hidden = false;
        message.focus();
        return;
      }
      // Never send the URL, query, fragment or page title with feedback.
      if (page && page.checked) {
        body.include_page = true;
        body.page = page.value;
      }
      error.hidden = true;
      submit.disabled = true;
      submit.textContent = 'Saving…';
      message.readOnly = true;
      if (page) page.disabled = true;
      try {
        // Signed-in pages already include the session's CSRF token.
        const token = window.cardsCsrfToken;
        const response = await fetch(form.action, {
          method: 'POST', referrerPolicy: 'no-referrer',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
          body: JSON.stringify(body)
        });
        const result = await response.json();
        if (!response.ok || !result.saved) {
          error.textContent = result.error || 'Could not save feedback. Please try again.';
          error.hidden = false;
          return;
        }
        form.reset();
        count.textContent = '0';
        if (dialog.open) {
          form.hidden = true;
          thanks.hidden = false;
          done.focus();
        } else {
          window.cardsApp.showToast('Feedback saved.', 'success');
        }
      } catch {
        // Keep the draft on screen if the connection drops.
        error.textContent = 'Could not confirm delivery. Check your connection and try again.';
        error.hidden = false;
      } finally {
        message.readOnly = false;
        if (page) page.disabled = false;
        submit.disabled = false;
        submit.textContent = 'Send feedback';
      }
    });
  }

  document.addEventListener('DOMContentLoaded', function () {
    setupFeedback();
    const tokenExchange = document.querySelector('[data-token-exchange]');
    if (tokenExchange) {
      const fragment = new URLSearchParams(window.location.hash.slice(1));
      const exchangeToken = fragment.get('token');
      if (exchangeToken) {
        window.history.replaceState(
          {},
          document.title,
          window.location.pathname + window.location.search
        );
        fetch(window.location.pathname, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': window.cardsCsrfToken
          },
          body: JSON.stringify({ exchange_token: exchangeToken })
        }).then(function (response) {
          return response.json();
        }).then(function (result) {
          window.location.replace(result.redirect_url || window.location.pathname);
        }).catch(function () {
          tokenExchange.textContent = 'This secure link could not be opened. Please request a new one.';
        });
      }
    }

    updateThemeButton(root.getAttribute('data-theme') || initialTheme);
    enhanceRichText();

    const siteHeader = document.querySelector('.site-header');
    const mobileHeaderQuery = window.matchMedia('(max-width: 820px)');
    let lastScrollY = window.scrollY;
    let headerHidden = false;

    function setHeaderHidden(hidden) {
      if (!siteHeader || headerHidden === hidden) {
        return;
      }
      siteHeader.classList.toggle('is-hidden-on-scroll', hidden);
      headerHidden = hidden;
    }

    function syncHeaderVisibility() {
      if (!siteHeader) {
        return;
      }
      if (!mobileHeaderQuery.matches) {
        setHeaderHidden(false);
        lastScrollY = window.scrollY;
        return;
      }

      const currentScrollY = window.scrollY;
      const scrollDelta = currentScrollY - lastScrollY;

      if (currentScrollY <= 24) {
        setHeaderHidden(false);
      } else if (scrollDelta > 8) {
        setHeaderHidden(true);
      } else if (scrollDelta < -8) {
        setHeaderHidden(false);
      }

      lastScrollY = currentScrollY;
    }

    syncHeaderVisibility();
    let scrollFramePending = false;
    function scheduleHeaderVisibility() {
      if (scrollFramePending) {
        return;
      }
      scrollFramePending = true;
      window.requestAnimationFrame(() => {
        scrollFramePending = false;
        syncHeaderVisibility();
      });
    }

    window.addEventListener('scroll', scheduleHeaderVisibility, { passive: true });
    if (typeof mobileHeaderQuery.addEventListener === 'function') {
      mobileHeaderQuery.addEventListener('change', syncHeaderVisibility);
    } else if (typeof mobileHeaderQuery.addListener === 'function') {
      // Safari versions that predate MediaQueryList.addEventListener.
      mobileHeaderQuery.addListener(syncHeaderVisibility);
    }

    const themeToggle = document.getElementById('themeToggle');
    if (themeToggle) {
      themeToggle.addEventListener('click', async function () {
        const current = root.getAttribute('data-theme') || 'light';
        await applyTheme(current === 'dark' ? 'light' : 'dark');
      });
    }

    document.querySelectorAll('form').forEach((form) => {
      // Feedback handles its own asynchronous submit and retry state.
      if (form.id === 'feedbackForm' || form.hasAttribute('data-ajax') || form.hasAttribute('data-master-action')) return;
      if ((form.method || '').toLowerCase() !== 'post') {
        return;
      }
      if (!form.querySelector('input[name="csrf_token"]') && window.cardsCsrfToken) {
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'csrf_token';
        input.value = window.cardsCsrfToken;
        form.appendChild(input);
      }

      form.addEventListener('submit', function (event) {
        const submitter = event.submitter;
        let submitIntent = form.querySelector('input[data-submit-intent="true"]');
        if (submitter && submitter.name) {
          if (!submitIntent) {
            submitIntent = document.createElement('input');
            submitIntent.type = 'hidden';
            submitIntent.dataset.submitIntent = 'true';
            form.appendChild(submitIntent);
          }
          submitIntent.name = submitter.name;
          submitIntent.value = submitter.value;
        } else if (submitIntent) {
          submitIntent.remove();
        }

        const submitButtons = form.querySelectorAll('button[type="submit"], input[type="submit"]');
        submitButtons.forEach((button) => {
          if (button.dataset.locked === 'true') {
            return;
          }
          button.dataset.locked = 'true';
          button.disabled = true;
          if (button.dataset.preserveSubmitLabel === 'true') {
            return;
          }
          if (button.tagName === 'BUTTON') {
            button.dataset.originalText = button.textContent;
            button.textContent = button.dataset.loadingText || 'Saving...';
          }
          if (button.tagName === 'INPUT') {
            button.dataset.originalValue = button.value;
            button.value = button.dataset.loadingText || 'Saving...';
          }
        });
      });
    });

    document.querySelectorAll('[data-random-placeholder="search"]').forEach((input) => {
      const placeholderMessages = [
        'Search decks, quizzes, and topics',
        'What do you want to learn today?',
        'Find your next study set',
        'Search the learning library',
        'Explore decks and quizzes',
        'Learn something new',
        'Search subjects, skills, or topics',
        'Find cards for any subject',
        'Discover your next challenge',
        'Start with a topic you love',
        'Search public study sets',
        'Find a deck to master',
        'Explore ideas worth learning',
        'What are you studying?',
        'Search for a skill or subject',
        'Find your next review session',
        'Browse decks made for learning',
        'Search knowledge, one card at a time',
        'Pick a topic and start learning',
        'Find a better way to study',
        'Stack the deck in your favor',
        'Study smarter with public decks',
        'Find tags you need now',
        'Explore new decks in seconds',
        'Find the right deck fast',
        'Pick a deck, then play it smart'
      ];
      const randomIndex = Math.floor(Math.random() * placeholderMessages.length);
      input.placeholder = placeholderMessages[randomIndex];
    });

    const mobileNavToggle = document.getElementById('mobileNavToggle');
    const primaryNav = document.getElementById('primaryNav');
    if (mobileNavToggle && primaryNav) {
      function setMobileNavOpen(open) {
        mobileNavToggle.setAttribute('aria-expanded', String(open));
        mobileNavToggle.setAttribute('aria-label', open ? 'Close navigation' : 'Open navigation');
        primaryNav.classList.toggle('is-open', open);
      }

      mobileNavToggle.addEventListener('click', function () {
        const isOpen = mobileNavToggle.getAttribute('aria-expanded') === 'true';
        setMobileNavOpen(!isOpen);
      });

      primaryNav.addEventListener('click', function (event) {
        if (event.target.closest('a')) {
          setMobileNavOpen(false);
        }
      });

      document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && mobileNavToggle.getAttribute('aria-expanded') === 'true') {
          setMobileNavOpen(false);
          mobileNavToggle.focus();
        }
      });
    }

    const reminder = document.getElementById('studyReminder');
    if (reminder && studyReminder.enabled) {
      const reminderStorageKey = studyReminder.scope
        ? 'cards-study-reminder-dismissed:' + studyReminder.scope
        : null;
      const now = new Date();
      const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
      const currentMinutes = now.getHours() * 60 + now.getMinutes();
      let dismissedDate = '';
      if (reminderStorageKey) {
        try { dismissedDate = localStorage.getItem(reminderStorageKey) || ''; } catch (error) {}
      }
      if (currentMinutes >= Number(studyReminder.minutes) && dismissedDate !== today) {
        reminder.hidden = false;
      }
      document.getElementById('dismissStudyReminder')?.addEventListener('click', function () {
        reminder.hidden = true;
        if (reminderStorageKey) {
          try { localStorage.setItem(reminderStorageKey, today); } catch (error) {}
        }
      });
    }

    if ('serviceWorker' in navigator && window.isSecureContext) {
      navigator.serviceWorker.register('/service-worker.js').catch(function () {
        // Offline support is optional; a failed registration must not affect study flows.
      });
    }

    document.querySelectorAll('[data-toggle-copy]').forEach((button) => {
      button.addEventListener('click', async function () {
        const target = document.getElementById(button.dataset.toggleCopy);
        if (!target) {
          return;
        }
        try {
          await navigator.clipboard.writeText(target.value || target.textContent || '');
          window.cardsApp.showToast('Copied to clipboard', 'success');
        } catch (error) {
          window.cardsApp.showToast('Could not copy right now', 'error');
        }
      });
    });

    const url = new URL(window.location.href);
    const notice = url.searchParams.get('notice');
    const level = url.searchParams.get('level') || 'success';
    if (notice) {
      window.cardsApp.showToast(notice, level);
      url.searchParams.delete('notice');
      url.searchParams.delete('level');
      window.history.replaceState({}, document.title, url.toString());
    }
  });
})();
