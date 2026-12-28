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
  // Mirror the pre-paint head script so the initial toggle label stays in sync.
  const validTheme = (value) => (value === 'dark' || value === 'light' ? value : '');
  const accountTheme = validTheme(userTheme);
  const guestTheme = validTheme(savedTheme);
  const initialTheme = isAuthenticated
    ? (accountTheme || guestTheme || 'dark')
    : (guestTheme || 'light');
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

  // Keep floating notices in one scrollable stack so they never cover each other.
  function noticeStack() {
    let stack = document.getElementById('cardsNotices');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'cardsNotices';
      document.body.append(stack);
    }
    return stack;
  }

  let errorNumber = 0;
  const errors = new Map();

  function clearError(source) {
    const notice = errors.get(source);
    if (!notice) return;
    if (source instanceof HTMLFormElement) {
      const ids = (source.getAttribute('aria-describedby') || '').split(' ').filter(id => id !== notice.id);
      if (ids.length) source.setAttribute('aria-describedby', ids.join(' '));
      else source.removeAttribute('aria-describedby');
    }
    notice.remove();
    errors.delete(source);
  }

  // A retry replaces only its own error. Dismiss never submits the form.
  function showError(message, source = 'page', button = null) {
    clearError(source);
    const form = source instanceof HTMLFormElement ? source : null;
    const notice = document.createElement('div');
    notice.className = 'feedback-message error';
    notice.id = 'cardsError' + (++errorNumber);
    const text = document.createElement('span');
    text.setAttribute('role', 'alert');
    text.textContent = message;
    const dismiss = document.createElement('button');
    dismiss.type = 'button';
    dismiss.className = 'btn-surface';
    dismiss.textContent = 'Dismiss';
    dismiss.setAttribute('aria-label', 'Dismiss error');
    dismiss.addEventListener('click', () => {
      clearError(source);
      const target = button?.isConnected ? button : form?.querySelector('[type=submit]');
      target?.focus();
    });
    notice.append(text, dismiss);
    errors.set(source, notice);

    // Keep modal errors inside the focus trap. Compact icons have no room
    // for a paragraph, so use the shared stack for those actions.
    if (form && !form.matches('.bookmark-form, .nav-search, .deck-star-rating, #masterResetForm')) {
      form.append(notice);
      notice.scrollIntoView({block: 'nearest', behavior: 'instant'});
    } else {
      const stack = noticeStack();
      stack.prepend(notice);
      stack.scrollTop = 0;
    }
    if (form) {
      const ids = form.getAttribute('aria-describedby') || '';
      form.setAttribute('aria-describedby', (ids + ' ' + notice.id).trim());
    }
  }

  // Delegation keeps suggestions working after an AJAX editor refresh.
  let suggestionTimer;
  document.addEventListener('input', event => {
    const input = event.target;
    if (!input.matches('#collaboratorUsername, #quizCollaboratorUsername')) return;
    clearTimeout(suggestionTimer);
    const form = input.form;
    let results = form.querySelector('[data-author-results]');
    if (!results) {
      results = document.createElement('div');
      results.dataset.authorResults = '';
      results.className = 'toolbar-row w-100';
      results.setAttribute('aria-live', 'polite');
      form.append(results);
    }
    results.replaceChildren();
    const username = input.value.trim();
    if (username.length < 3) return;
    suggestionTimer = setTimeout(async () => {
      const resource = form.querySelector('[name=deck_id], [name=quiz_id]');
      if (!resource) return;
      try {
        const response = await fetch('/collaborators/suggest', {
          method: 'POST',
          headers: {'Content-Type': 'application/json', 'X-CSRFToken': window.cardsCsrfToken},
          body: JSON.stringify({username, [resource.name]: resource.value})
        });
        if (!response.ok) throw new Error();
        const {names} = await response.json();
        // Ignore delayed responses after the search changes.
        if (input.value.trim() !== username || !input.isConnected) return;
        results.textContent = names.length ? 'Matches ' : 'No matching usernames';
        for (const name of names) {
          const choice = document.createElement('button');
          choice.type = 'button';
          choice.className = 'btn-surface';
          choice.textContent = name;
          choice.onclick = () => {
            input.value = name;
            results.replaceChildren();
            input.focus();
          };
          results.append(choice);
        }
      } catch {
        if (input.value.trim() === username) results.textContent = 'Enter the full username to continue.';
      }
    }, 300);
  });

  window.cardsApp = {
    enhanceRichText,
    renderRichText,
    showError,
    clearError,
    showToast(message, level) {
      if (level === 'error') return showError(message);
      const toast = document.createElement('div');
      toast.className = 'feedback-message success';
      toast.setAttribute('role', 'status');
      toast.textContent = message;
      noticeStack().append(toast);
      setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transition = 'opacity 260ms ease';
        setTimeout(() => toast.remove(), 260);
      }, 2400);
    }
  };

  // Small interactions only need the confirmed state, not another HTML page.
  function showCommunityResult(form, result) {
    if (form.dataset.ajax === 'copy') {
      // Avoid sending a second copy request when the visitor wants to edit it.
      const link = document.createElement('a');
      link.href = result.edit_url;
      link.className = 'btn-surface';
      link.textContent = 'Edit my copy';
      form.replaceWith(link);
      window.cardsApp.showToast('Copy saved to your account.', 'success');
      return;
    }
    if (form.dataset.ajax === 'bookmark') {
      const button = form.querySelector('button');
      form.dataset.saved = String(result.saved);
      if (form.classList.contains('bookmark-form')) {
        button.classList.toggle('is-bookmarked', result.saved);
        const kind = form.dataset.kind || 'deck';
        button.title = result.saved ? 'Remove this ' + kind + ' from your bookmarks' : 'Bookmark this ' + kind;
        button.setAttribute('aria-label', button.title);
      } else {
        button.textContent = result.saved ? 'Remove Save' : 'Save Quiz';
      }
      return;
    }
    const count = result.count + (result.count === 1 ? ' rating' : ' ratings');
    const average = result.average.toFixed(1);
    // Update only the summary next to the submitted stars.
    const summary = form.closest('.public-deck-facts-row').querySelector('.deck-rating-summary');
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
    }
    window.cardsApp.showToast('Rating saved.', 'success');
  }

  // Match drafts by action and record ID, never by position in a reordered list.
  function formKey(form) {
    const ids = [...form.querySelectorAll('input[type=hidden][name$="_id"]')];
    return JSON.stringify([form.getAttribute('action'), ...ids.map(field => field.value)]);
  }

  function preserveDrafts(current, next, submitted) {
    if (current.dataset.page === 'review_queue' || current.dataset.page === 'master') return;
    const forms = new Map([...next.querySelectorAll('form')].map(form => [formKey(form), form]));
    for (const form of current.querySelectorAll('form')) {
      if (form.method !== 'post' || (form === submitted && !form.dataset.changedDuringSave)) continue;
      const replacement = forms.get(formKey(form));
      if (!replacement) continue;
      // Only copy edited fields. Server permissions, hidden IDs and tokens stay authoritative.
      const fields = form.querySelectorAll('input, textarea, select');
      const targets = replacement.querySelectorAll('input, textarea, select');
      const opened = form.closest('details[open]:not(.delete-confirm)');
      if (opened && replacement.closest('details')) replacement.closest('details').open = true;
      fields.forEach((field, index) => {
        const target = targets[index];
        if (!target || field.name !== target.name || field.type !== target.type ||
            ['hidden', 'password'].includes(field.type) || field.readOnly) return;
        if (field.type === 'file') {
          if (field.files.length) target.files = field.files;
        } else if (['checkbox', 'radio'].includes(field.type)) {
          if (field.checked !== field.defaultChecked) target.checked = field.checked;
        } else if (field.tagName === 'SELECT') {
          if (field.dataset.edited) target.value = field.value;
        } else if (field.value !== field.defaultValue) target.value = field.value;
        if (field.dataset.edited) target.dataset.edited = 'true';
      });
      if (form.dataset.dirty) replacement.dataset.dirty = 'true';
      // Saving another form must not erase this draft's unresolved error.
      const existing = errors.get(form);
      if (existing && form !== submitted) {
        showError(existing.querySelector('[role=alert]').textContent, replacement);
      }
    }
    // Bulk selections are associated with a form outside their card rows.
    if (submitted?.id !== 'bulkCardForm') {
      const checked = new Set([...current.querySelectorAll('[name=card_ids]:checked')].map(el => el.value));
      next.querySelectorAll('[name=card_ids]').forEach(el => { el.checked = checked.has(el.value); });
    }
  }

  document.addEventListener('input', event => {
    const form = event.target.form;
    if (!form) return;
    if (form.hasAttribute('aria-busy')) form.dataset.changedDuringSave = 'true';
    if (form.matches('.track-unsaved-form')) form.dataset.dirty = 'true';
    if (event.target.tagName === 'SELECT') event.target.dataset.edited = 'true';
  });

  // Find the corresponding control before replacing the old form. If the
  // action removed its own row, move to the updated section instead.
  function nextFocus(next, submitted, button) {
    const active = document.activeElement;
    if (active !== document.body && !active.closest('main')) return null;
    const origin = active === document.body ? button : active;
    if (origin?.id && next.querySelector('#' + CSS.escape(origin.id))) {
      return next.querySelector('#' + CSS.escape(origin.id));
    }
    if (next.dataset.page === 'review_queue' || next.dataset.page === 'master') {
      return next.querySelector('[data-practice], .completion-message');
    }
    const source = origin?.form || submitted;
    if (!source) return null;
    const key = formKey(source);
    const match = [...next.querySelectorAll('form')].find(form => formKey(form) === key);
    if (!match) return next.querySelector('#deck-editor, #quiz-editor, h1');
    if (match.closest('details:not([open])')) return match.closest('details').querySelector('summary');
    const buttons = [...match.querySelectorAll('button:enabled')];
    return buttons.find(el => el.name === origin?.name && el.value === origin?.value) || buttons[0];
  }

  // Reuse the server's validation and rendered lists. Only mount the matching
  // main region, never the response scripts, header or feedback dialog.
  async function updatePage(url, submitted = null, data = null, historyMode = 'replaceState', button = null) {
    const main = document.querySelector('main');
    if (main.hasAttribute('aria-busy')) {
      window.cardsApp.showToast('Please wait for the current change to finish.', 'info');
      return;
    }
    main.setAttribute('aria-busy', 'true');
    try {
      const headers = {Accept: 'text/html'};
      if (data) headers['X-CSRFToken'] = window.cardsCsrfToken;
      const response = await fetch(url, {
        method: data ? 'POST' : 'GET', body: data, headers, mode: 'same-origin', cache: 'no-store'
      });
      if (response.headers.get('content-type')?.includes('application/json')) {
        const result = await response.json();
        throw new Error(result.error?.message || result.error || 'Could not confirm the change.');
      }
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = doc.querySelector('main');
      const destination = new URL(response.url);
      const notice = destination.searchParams.get('notice');
      if (!response.ok || destination.searchParams.get('level') === 'error') {
        throw new Error(notice || doc.querySelector('.alert-danger')?.textContent.trim() ||
          'Request failed. Check your session and try again.');
      }
      if (!next || next.dataset.page !== main.dataset.page || !!next.dataset.token !== !!main.dataset.token) {
        throw new Error('Your session may have changed. Check your sign-in before continuing.');
      }

      // Wait for Bootstrap to remove the backdrop before replacing its dialog.
      const modal = main.querySelector('.modal.show');
      if (modal) {
        await new Promise(resolve => {
          modal.addEventListener('hidden.bs.modal', resolve, {once: true});
          bootstrap.Modal.getOrCreateInstance(modal).hide();
        });
      }
      preserveDrafts(main, next, submitted);
      const focusTarget = next.querySelector('[data-recovery-codes]') || nextFocus(next, submitted, button);
      const position = window.scrollY;
      const oldUrl = new URL(location.href);
      next.querySelectorAll('script').forEach(script => script.remove());
      // Release references to removed forms, including any old dialog controls.
      for (const source of errors.keys()) {
        if (source instanceof HTMLFormElement && main.contains(source)) clearError(source);
      }
      clearError('navigation');
      main.replaceChildren(...next.childNodes);
      main.classList.add('updated-content');
      // A password change rotates the session token, including forms outside main.
      main.dataset.token = window.cardsCsrfToken = next.dataset.token;
      document.querySelectorAll('input[name=csrf_token]').forEach(field => { field.value = window.cardsCsrfToken; });
      // Keep the surrounding shell intact when a profile or reminder changes.
      const username = doc.querySelector('[data-current-name]');
      if (username) document.querySelector('[data-current-name]').textContent = username.textContent;
      if (submitted?.querySelector('#studyReminderEnabled')) {
        document.getElementById('studyReminder').hidden = true;
      }
      document.title = doc.title;
      destination.searchParams.delete('notice');
      destination.searchParams.delete('level');
      if (data && !response.redirected) destination.href = location.href;
      if (historyMode) history[historyMode]({}, '', destination);
      main.dataset.currentUrl = location.href;
      if (main.dataset.page === 'search') {
        document.getElementById('navSearchInput').value = destination.searchParams.get('q') || '';
      }
      enhanceRichText(main);
      bindForms(main);
      document.dispatchEvent(new Event('cardsUpdated'));
      const message = notice || main.querySelector('.alert-success')?.textContent.trim();
      if (message) window.cardsApp.showToast(message, 'success');
      const editor = main.querySelector('#deck-editor, #quiz-editor');
      if (main.querySelector('[data-recovery-codes]')) {
        main.querySelector('[data-recovery-codes]').scrollIntoView({block: 'center'});
      } else if (editor && ['deck_id', 'quiz_id'].some(key =>
        oldUrl.searchParams.get(key) !== destination.searchParams.get(key))) {
        editor.scrollIntoView({block: 'start'});
      } else {
        window.scrollTo({top: data ? position : 0, behavior: 'instant'});
      }
      if (focusTarget && focusTarget.getClientRects().length) {
        if (focusTarget.tabIndex < 0) focusTarget.tabIndex = -1;
        focusTarget.focus({preventScroll: true});
        if (focusTarget.matches(':focus-visible')) {
          focusTarget.scrollIntoView({block: 'nearest', behavior: 'instant'});
        }
      }
    } finally {
      main.removeAttribute('aria-busy');
    }
  }

  const SEARCH_SECTION_PARAMS = {
    decks: 'deck_page',
    quizzes: 'quiz_page',
    collections: 'collection_page',
  };


  function searchFilterSignature(url) {
    const params = [...new URL(url, location.href).searchParams.entries()]
      .filter(([key]) => (
        !['page', 'page_size', 'deck_page', 'quiz_page', 'collection_page'].includes(key)
      ))
      .sort(([keyA, valueA], [keyB, valueB]) => (
        keyA === keyB ? valueA.localeCompare(valueB) : keyA.localeCompare(keyB)
      ));
    return JSON.stringify(params);
  }

  function searchSectionPageFromUrl(url, sectionName) {
    const parsed = new URL(url, location.href);
    const raw = parsed.searchParams.get(SEARCH_SECTION_PARAMS[sectionName])
      || parsed.searchParams.get('page') || '1';
    const page = Number(raw);
    return Number.isInteger(page) && page > 0 ? page : 1;
  }

  function searchPageTuple(url) {
    const pages = {};
    Object.keys(SEARCH_SECTION_PARAMS).forEach((sectionName) => {
      pages[sectionName] = searchSectionPageFromUrl(url, sectionName);
    });
    return pages;
  }

  // Keep untouched section pagers pointing at the current page tuple after a section swap.
  function syncSearchSectionPagers(main, destination, replacedSection) {
    const pages = searchPageTuple(destination);
    main.querySelectorAll('[data-search-section]').forEach((section) => {
      const sectionName = section.dataset.searchSection;
      if (sectionName === replacedSection) return;
      section.querySelectorAll('nav.pagination-nav a[href]').forEach((link) => {
        const target = new URL(link.getAttribute('href'), location.href);
        const ownPage = searchSectionPageFromUrl(target, sectionName);
        Object.entries(SEARCH_SECTION_PARAMS).forEach(([name, param]) => {
          const page = name === sectionName ? ownPage : pages[name];
          target.searchParams.set(param, String(page));
        });
        link.setAttribute('href', target.pathname + target.search + target.hash);
      });
    });
  }

  // Swap only the clicked search section so filters, other pages and scroll stay useful.
  async function updateSearchSection(url, sectionName, historyMode = 'pushState', restoreScroll = null) {
    const main = document.querySelector('main');
    if (!main || main.dataset.page !== 'search') {
      window.location.assign(url);
      return;
    }
    if (main.hasAttribute('aria-busy')) {
      window.cardsApp.showToast('Please wait for the current change to finish.', 'info');
      return;
    }
    const current = main.querySelector(`[data-search-section="${sectionName}"]`);
    if (!current) {
      window.location.assign(url);
      return;
    }
    main.setAttribute('aria-busy', 'true');
    const scrollPosition = window.scrollY;
    try {
      const response = await fetch(url, {
        headers: {Accept: 'text/html', 'X-Search-Section': sectionName},
        mode: 'same-origin', cache: 'no-store'
      });
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      const nextMain = doc.querySelector('main');
      const destination = new URL(response.url);
      const notice = destination.searchParams.get('notice');
      if (!response.ok || destination.searchParams.get('level') === 'error') {
        throw new Error(notice || doc.querySelector('.alert-danger')?.textContent.trim() ||
          'Could not load the requested results. Check your connection and try again.');
      }
      let nextSection;
      if (nextMain) {
        // Fall back to a full page if a proxy drops the section header.
        if (nextMain.dataset.page !== 'search' ||
            !!nextMain.dataset.token !== !!main.dataset.token) {
          throw new Error('Your session may have changed. Check your sign-in before continuing.');
        }
        nextSection = nextMain.querySelector(`[data-search-section="${sectionName}"]`);
      } else {
        const sections = [...doc.querySelectorAll('[data-search-section]')];
        nextSection = sections.length === 1 && sections[0].dataset.searchSection === sectionName
          ? sections[0] : null;
        if (!nextSection) {
          throw new Error('The requested result section is no longer available.');
        }
        if ((nextSection.dataset.searchAuthenticated === 'true') !== !!main.dataset.token) {
          throw new Error('Your session may have changed. Check your sign-in before continuing.');
        }
      }
      if (!nextSection) {
        throw new Error('The requested result section is no longer available.');
      }
      clearError('navigation');
      current.replaceWith(nextSection);
      syncSearchSectionPagers(main, destination, sectionName);
      // Partial responses can rotate CSRF tokens with their fresh forms.
      const partialToken = nextSection.dataset.searchToken
        || nextSection.querySelector('input[name=csrf_token]')?.value
        || '';
      const nextToken = nextMain
        ? (nextMain.dataset.token || '')
        : (partialToken || main.dataset.token || '');
      main.dataset.token = window.cardsCsrfToken = nextToken;
      document.querySelectorAll('input[name=csrf_token]').forEach(field => {
        field.value = window.cardsCsrfToken;
      });
      if (nextMain) {
        document.title = doc.title;
      }
      destination.searchParams.delete('notice');
      destination.searchParams.delete('level');
      if (historyMode) {
        history[historyMode](
          {searchSection: sectionName, scrollY: scrollPosition}, '', destination
        );
      }
      main.dataset.currentUrl = location.href;
      const navSearch = document.getElementById('navSearchInput');
      if (navSearch) navSearch.value = destination.searchParams.get('q') || '';
      enhanceRichText(nextSection);
      bindForms(nextSection);
      document.dispatchEvent(new Event('cardsUpdated'));
      window.scrollTo({
        top: Number.isFinite(restoreScroll) ? restoreScroll : scrollPosition,
        behavior: 'instant',
      });
      const heading = nextSection.querySelector('h2');
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({preventScroll: true});
        // Restored history scroll takes precedence over heading auto-scrolling.
        if (heading.matches(':focus-visible') && !Number.isFinite(restoreScroll)) {
          heading.scrollIntoView({block: 'start', behavior: 'instant'});
        }
      }
    } catch (error) {
      showError(error.message || 'Could not load the requested results.', 'navigation');
    } finally {
      main.removeAttribute('aria-busy');
    }
  }

  // Delegation also works for forms inserted by a search or editor update.
  document.addEventListener('submit', async event => {
    const form = event.target;
    if (event.defaultPrevented || !form.hasAttribute('data-ajax')) return;
    event.preventDefault();
    if (form.hasAttribute('aria-busy')) return;
    // These actions can switch editors and discard another form's draft.
    if (form.hasAttribute('data-switch-editor') &&
        [...document.querySelectorAll('main [data-dirty]')].some(other => other !== form) &&
        !confirm('Leave this editor with unsaved changes?')) return;
    delete form.dataset.changedDuringSave;
    const data = new FormData(form);
    const button = event.submitter;
    if (button?.name) data.append(button.name, button.value);
    if (form.dataset.ajax === 'bookmark') data.set('saved', String(form.dataset.saved !== 'true'));
    // A field named "action" can shadow form.action, so read the HTML attribute.
    const url = new URL(form.getAttribute('action') || location.href, location.href);
    if (url.origin !== location.origin) return;
    // Include submit buttons outside the form, such as Reset Progress.
    const controls = [...form.elements].filter(el => el.matches('button:enabled, input[type=submit]:enabled'));
    form.setAttribute('aria-busy', 'true');
    controls.forEach(control => { control.disabled = true; });
    try {
      if (form.dataset.ajax === 'page') {
        if (form.method === 'get') {
          url.search = new URLSearchParams(data);
          await updatePage(url, form, null, 'pushState', button);
        } else {
          await updatePage(url, form, data, 'replaceState', button);
        }
        clearError(form);
        return;
      }
      const response = await fetch(url, {
        method: 'POST', body: data, mode: 'same-origin',
        headers: {'X-CSRFToken': window.cardsCsrfToken, Accept: 'application/json'}
      });
      if (!response.headers.get('content-type')?.includes('application/json')) {
        throw new Error('Could not confirm the change. Check your sign-in.');
      }
      const result = await response.json();
      if (!response.ok) throw new Error(result.error?.message || result.error || 'Unable to save.');
      clearError(form);
      showCommunityResult(form, result);
    } catch (error) {
      const message = error instanceof TypeError ? 'Could not confirm the change. Check your connection.' : error.message;
      showError(message, form, button);
    } finally {
      controls.forEach(control => { control.disabled = false; });
      form.removeAttribute('aria-busy');
    }
  });

  function bindForms(container) {
    container.querySelectorAll('form').forEach((form) => {
      // AJAX handlers keep their own submit state.
      if (form.id === 'feedbackForm' || form.hasAttribute('data-ajax')) return;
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
  }

  function setupFeedback() {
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
      // Keep delivery failures visible while the visitor edits their draft.
      if (message.value.trim() && error.dataset.validation) error.hidden = true;
    });

    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (submit.disabled) return;
      const body = { message: message.value.trim() };
      if (!body.message) {
        error.dataset.validation = 'true';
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
      delete error.dataset.validation;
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
        error.hidden = true;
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

  // A tab left open across a fifteen-minute boundary needs only the new featured rows.
  // Hidden tabs wait until visible again; focused controls, drafts and other sessions stay untouched.
  function scheduleFeatured(main) {
    const section = main.querySelector('#homepageFeatured');
    if (!section) return;
    const deadline = Number(section.dataset.until) * 1000;
    const idle = () => !document.hidden
      && !section.contains(document.activeElement)
      && !section.querySelector('[aria-busy=true]');

    async function refresh() {
      if (!idle()) {
        // Wait for a hidden tab to become visible before fetching.
        if (document.hidden) {
          document.addEventListener('visibilitychange', refresh, { once: true });
        } else {
          setTimeout(refresh, 10000);
        }
        return;
      }
      try {
        const response = await fetch('/', { mode: 'same-origin', cache: 'no-store', redirect: 'error' });
        if (response.ok) {
          const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
          const next = doc.querySelector('#homepageFeatured');
          if (next && doc.querySelector('main')?.dataset.token === main.dataset.token
              && next.dataset.until !== section.dataset.until && idle()) {
            section.replaceWith(next);
            scheduleFeatured(main);
            return;
          }
        }
      } catch {
        // Keep working links in place during a network interruption.
      }
      setTimeout(refresh, 60000);
    }
    setTimeout(refresh, Math.max(1000, Math.min(900000, deadline - Date.now() + 500)));
  }

  document.addEventListener('DOMContentLoaded', function () {
    setupFeedback();
    // Quiz and deck editors both need a warning on reload or external navigation.
    if (document.querySelector('.track-unsaved-form')) {
      window.addEventListener('beforeunload', event => {
        if (document.querySelector('.track-unsaved-form[data-dirty]')) {
          event.preventDefault();
          event.returnValue = '';
        }
      });
    }
    // Keep search filters, pagination and browser history in sync.
    const main = document.querySelector('main');
    if (main.dataset.page === 'index') scheduleFeatured(main);
    if (main.dataset.page === 'search') document.querySelector('.nav-search').dataset.ajax = 'page';
    const listPages = ['admin_feedback', 'library', 'creator_profile', 'saved_decks', 'saved_quizzes'];
    if (main.querySelector('form[data-ajax="page"]') || listPages.includes(main.dataset.page)) {
      const navigate = (url, mode) => updatePage(url, null, null, mode)
        .catch(() => showError('Could not load the requested page. Check your connection and try again.', 'navigation'));
      main.addEventListener('click', event => {
        const link = event.target.closest('a[href]');
        if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey ||
            event.shiftKey || event.altKey || link.target || link.hasAttribute('download')) return;
        const url = new URL(link.href);
        if (url.origin !== location.origin || url.pathname !== location.pathname ||
            url.searchParams.has('format') || url.search === location.search) return;
        if (main.dataset.page === 'search' && link.closest('[data-search-section] nav.pagination-nav')) {
          event.preventDefault();
          const section = link.closest('[data-search-section]');
          void updateSearchSection(url, section.dataset.searchSection, 'pushState');
          return;
        }
        if (main.querySelector('[data-dirty]') && !confirm('Leave this editor with unsaved changes?')) {
          event.preventDefault();
          return;
        }
        event.preventDefault();
        navigate(url, 'pushState');
      });
      window.addEventListener('popstate', event => {
        // Jumping to a section of the same editor should leave drafts in place.
        const previous = new URL(main.dataset.currentUrl);
        if (previous.pathname === location.pathname && previous.search === location.search &&
            previous.hash !== location.hash) {
          main.dataset.currentUrl = location.href;
          return;
        }
        // Back/Forward must not throw away an in-progress editor draft.
        if (main.querySelector('[data-dirty]') && !confirm('Leave this editor with unsaved changes?')) {
          history.pushState({}, '', main.dataset.currentUrl);
          return;
        }
        if (main.dataset.page === 'search' &&
            searchFilterSignature(previous) === searchFilterSignature(location.href)) {
          const changed = [...main.querySelectorAll('[data-search-section]')]
            .map(section => section.dataset.searchSection)
            .filter(sectionName => {
              const section = main.querySelector(`[data-search-section="${sectionName}"]`);
              return Number(section.dataset.searchPage) !== searchSectionPageFromUrl(location.href, sectionName);
            });
          if (changed.length === 1) {
            const restore = Number.isFinite(event.state?.scrollY) ? event.state.scrollY : null;
            void updateSearchSection(location.href, changed[0], null, restore);
            return;
          }
        }
        navigate(location.href, null);
      });
      main.dataset.currentUrl = location.href;
    }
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

    bindForms(document);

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
      // Let this page finish loading before the worker fetches offline assets.
      window.addEventListener('load', function () {
        navigator.serviceWorker.register('/service-worker.js').catch(function () {
          // Study flows also work without offline support.
        });
      }, { once: true });
    }

    // Delegation keeps newly created export buttons working.
    document.addEventListener('click', async event => {
        const button = event.target.closest('[data-toggle-copy]');
        if (!button) return;
        const target = document.getElementById(button.dataset.toggleCopy);
        if (!target) {
          return;
        }
        try {
          await navigator.clipboard.writeText(target.value || target.textContent || '');
          clearError('clipboard');
          window.cardsApp.showToast('Copied to clipboard', 'success');
        } catch (error) {
          showError('Could not copy right now.', 'clipboard', button);
        }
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
