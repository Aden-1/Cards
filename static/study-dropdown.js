// Enhance the Study Cards deck picker with a checkbox multi-select dropdown.
// The native select stays as a no-JavaScript fallback and single study route.
(() => {
  const form = document.querySelector('[data-study-dropdown-form]');
  if (!form) return;
  const root = form.querySelector('[data-study-dropdown]');
  const fallback = form.querySelector('[data-study-fallback]');
  const trigger = form.querySelector('[data-study-dropdown-toggle]');
  const menu = form.querySelector('[data-study-dropdown-menu]');
  const summary = form.querySelector('[data-study-dropdown-summary]');
  const status = form.querySelector('[data-study-dropdown-status]');
  const optionsHost = form.querySelector('[data-study-dropdown-options]');
  const searchInput = form.querySelector('[data-study-dropdown-search]');
  const emptyNote = form.querySelector('[data-study-dropdown-empty]');
  const moreButton = form.querySelector('[data-study-dropdown-more]');
  if (!root || !trigger || !menu || !summary || !optionsHost) return;

  const maxDecks = Number(form.dataset.maxDecks) || 20;
  const pickerUrl = form.dataset.studyPickerUrl || '';
  const pageSize = Number(form.dataset.studyPickerPageSize) || 20;
  const selectedDecks = new Map();
  let nextPage = Number(form.dataset.studyPickerNextPage) || null;
  let currentQuery = '';
  let searchTimer = null;
  let latestRequest = 0;

  const visibleBoxes = () => Array.from(optionsHost.querySelectorAll('input[name="deck"]'));
  const isOpen = () => trigger.getAttribute('aria-expanded') === 'true';

  // Disable the fallback controls so they never join an enhanced submission.
  fallback?.querySelectorAll('select, input, button, textarea').forEach(control => {
    control.disabled = true;
  });
  if (fallback) fallback.hidden = true;
  root.hidden = false;

  function summaryText(count) {
    if (!count) return 'Choose decks...';
    return count + (count === 1 ? ' deck selected' : ' decks selected');
  }

  function setStatus(message) {
    if (status) status.textContent = message;
  }

  function syncSummary(message) {
    const count = selectedDecks.size;
    summary.textContent = summaryText(count);
    setStatus(message || (count ? summaryText(count) : 'No decks selected'));
  }

  function optionInfo(box) {
    const count = Number(box.dataset.deckCount) || 0;
    return {
      title: box.dataset.deckTitle || '',
      count,
      url: box.dataset.studyUrl || ('/decks/' + encodeURIComponent(box.value) + '/study'),
    };
  }

  function createOption(deck) {
    const slug = String(deck.slug || '');
    const deckId = String(deck.deck_id || slug);
    const description = String(deck.description || deck.title || '');
    const count = Number(deck.card_count) || 0;
    const url = deck.study_url || deck.url
      || ('/decks/' + encodeURIComponent(slug) + '/study');
    const label = document.createElement('label');
    label.className = 'form-check study-dropdown-option';
    label.dataset.studyOption = '';
    label.htmlFor = 'studyDeckOption' + deckId;
    const box = document.createElement('input');
    box.className = 'form-check-input';
    box.type = 'checkbox';
    box.name = 'deck';
    box.value = slug;
    box.id = label.htmlFor;
    box.dataset.studyUrl = url;
    box.dataset.deckId = deckId;
    box.dataset.deckTitle = description;
    box.dataset.deckCount = String(count);
    box.checked = selectedDecks.has(slug);
    const text = document.createElement('span');
    text.className = 'form-check-label text-break';
    text.textContent = description + ' ';
    const countSpan = document.createElement('span');
    countSpan.className = 'small-muted';
    countSpan.textContent = `(${count} card${count === 1 ? '' : 's'})`;
    text.append(countSpan);
    label.append(box, text);
    return label;
  }

  function setOpen(open, focusTarget) {
    trigger.setAttribute('aria-expanded', String(open));
    root.classList.toggle('is-open', open);
    menu.hidden = !open;
    if (open) {
      positionMenu();
    } else {
      // Let the next open measure and choose its own side.
      menu.style.maxHeight = '';
    }
    if (open && focusTarget) focusTarget.focus({preventScroll: true});
  }

  // Flip above the trigger when there is more room there, and never exceed the viewport.
  function positionMenu() {
    if (!isOpen() || menu.hidden) return;
    const rootFontSize = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const gap = rootFontSize * 0.35;
    const edge = 12;
    const viewportHeight = window.innerHeight || document.documentElement.clientHeight;
    const triggerRect = trigger.getBoundingClientRect();
    const container = menu.offsetParent || root;
    const containerRect = container.getBoundingClientRect();
    const spaceBelow = Math.max(0, viewportHeight - triggerRect.bottom - gap - edge);
    const spaceAbove = Math.max(0, triggerRect.top - gap - edge);

    // Measure the full list before applying the viewport cap.
    menu.style.maxHeight = 'none';
    const desiredHeight = Math.min(menu.scrollHeight, 24 * rootFontSize);
    const openAbove = spaceBelow < desiredHeight && spaceAbove > spaceBelow;
    const available = openAbove ? spaceAbove : spaceBelow;
    menu.style.maxHeight = Math.max(0, Math.floor(Math.min(desiredHeight, available))) + 'px';
    menu.dataset.placement = openAbove ? 'top' : 'bottom';
    if (openAbove) {
      menu.style.top = 'auto';
      menu.style.bottom = Math.ceil(containerRect.bottom - triggerRect.top + gap) + 'px';
    } else {
      menu.style.top = Math.ceil(triggerRect.bottom - containerRect.top + gap) + 'px';
      menu.style.bottom = 'auto';
    }
  }

  function close() {
    if (isOpen()) setOpen(false);
  }

  function renderDecks(decks, append, previousCount, pagerFocused) {
    if (!append) optionsHost.replaceChildren();
    decks.forEach(deck => optionsHost.append(createOption(deck)));
    const hasOptions = visibleBoxes().length > 0;
    if (emptyNote) {
      emptyNote.textContent = 'No matching decks.';
      emptyNote.hidden = hasOptions;
    }
    if (moreButton) {
      moreButton.hidden = !nextPage;
      moreButton.disabled = false;
      moreButton.textContent = 'Load more decks';
    }
    // Keep keyboard focus on the pager or the first newly added option.
    if (pagerFocused && moreButton) {
      if (nextPage) {
        moreButton.focus({preventScroll: true});
      } else {
        const box = visibleBoxes()[previousCount] || visibleBoxes().slice(-1)[0];
        box?.focus({preventScroll: true});
      }
    }
    syncSummary(
      !append && !decks.length && currentQuery ? 'No decks match that search.' : undefined,
    );
    positionMenu();
  }

  async function loadDecks(pageNumber, query, append) {
    if (!pickerUrl) return;
    const requestId = ++latestRequest;
    const previousCount = visibleBoxes().length;
    // A disabled control loses focus, so record this before disabling the pager.
    const pagerFocused = append && document.activeElement === moreButton;
    if (moreButton) {
      moreButton.disabled = true;
      if (append) moreButton.textContent = 'Loading...';
    }
    setStatus('Loading decks...');
    try {
      const url = new URL(pickerUrl, window.location.href);
      url.searchParams.set('page', String(pageNumber));
      url.searchParams.set('page_size', String(pageSize));
      if (query) url.searchParams.set('q', query);
      const response = await fetch(url, {
        headers: {Accept: 'application/json'},
        mode: 'same-origin',
        cache: 'no-store',
        credentials: 'same-origin',
      });
      if (!response.ok) throw new Error();
      const data = await response.json();
      // Ignore delayed responses after the query or page has changed.
      if (requestId !== latestRequest) return;
      const decks = Array.isArray(data.decks) ? data.decks : [];
      nextPage = data.has_next && data.next_page ? Number(data.next_page) : null;
      renderDecks(decks, append, previousCount, pagerFocused);
    } catch {
      if (requestId !== latestRequest) return;
      if (moreButton) {
        moreButton.disabled = false;
        moreButton.textContent = 'Load more decks';
        if (pagerFocused) moreButton.focus({preventScroll: true});
      }
      if (!append && emptyNote && !visibleBoxes().length) {
        emptyNote.textContent = 'Could not load decks. Try again.';
        emptyNote.hidden = false;
      }
      setStatus('Could not load decks. Try again.');
    }
  }

  trigger.addEventListener('click', () => setOpen(!isOpen()));
  trigger.addEventListener('keydown', event => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    setOpen(true);
    const list = visibleBoxes();
    const target = event.key === 'ArrowDown' ? list[0] : list[list.length - 1];
    if (target) target.focus();
    else searchInput?.focus();
  });

  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      trigger.focus();
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const list = visibleBoxes();
    if (event.target === searchInput) {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      if (!list.length) return;
      event.preventDefault();
      (event.key === 'ArrowDown' ? list[0] : list[list.length - 1]).focus();
      return;
    }
    const index = list.indexOf(document.activeElement);
    if (index < 0) return;
    event.preventDefault();
    let next = index;
    if (event.key === 'ArrowDown') next = (index + 1) % list.length;
    else if (event.key === 'ArrowUp') next = (index - 1 + list.length) % list.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = list.length - 1;
    list[next]?.focus();
  });

  optionsHost.addEventListener('change', event => {
    const box = event.target.closest('input[name="deck"]');
    if (!box) return;
    if (box.checked) {
      if (!selectedDecks.has(box.value) && selectedDecks.size >= maxDecks) {
        box.checked = false;
        syncSummary('Choose up to ' + maxDecks + ' decks.');
        return;
      }
      selectedDecks.set(box.value, optionInfo(box));
    } else {
      selectedDecks.delete(box.value);
    }
    syncSummary();
  });

  searchInput?.addEventListener('input', () => {
    clearTimeout(searchTimer);
    // Invalidate in-flight results immediately so stale decks cannot render
    // while the debounce timer waits to start the next request.
    latestRequest += 1;
    // Wait for typing to settle before asking the server for matching decks.
    searchTimer = setTimeout(() => {
      currentQuery = searchInput.value.trim();
      loadDecks(1, currentQuery, false);
    }, 250);
  });
  searchInput?.addEventListener('keydown', event => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    clearTimeout(searchTimer);
    currentQuery = searchInput.value.trim();
    loadDecks(1, currentQuery, false);
  });

  moreButton?.addEventListener('click', () => {
    if (!nextPage) return;
    loadDecks(nextPage, currentQuery, true);
  });

  // Close on outside pointer/touch or click, and on Escape anywhere.
  const closeOutside = event => {
    if (isOpen() && !root.contains(event.target)) close();
  };
  document.addEventListener('pointerdown', closeOutside);
  document.addEventListener('click', closeOutside);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !isOpen()) return;
    event.preventDefault();
    close();
    trigger.focus();
  });
  window.addEventListener('resize', positionMenu);
  window.addEventListener('scroll', event => {
    // Scrolling inside the option list should not move the list itself.
    if (event.target instanceof Node && menu.contains(event.target)) return;
    positionMenu();
  }, true);

  form.addEventListener('submit', event => {
    const chosen = Array.from(selectedDecks, ([slug, info]) => ({value: slug, ...info}));
    if (!chosen.length) {
      event.preventDefault();
      syncSummary('Choose at least one deck to study.');
      setOpen(true);
      const firstBox = visibleBoxes()[0];
      if (firstBox) firstBox.focus();
      else searchInput?.focus();
      return;
    }
    if (chosen.length > maxDecks) {
      event.preventDefault();
      setStatus('Choose up to ' + maxDecks + ' decks.');
      return;
    }
    if (chosen.length === 1) {
      event.preventDefault();
      const url = chosen[0].url || ('/decks/' + encodeURIComponent(chosen[0].value) + '/study');
      window.location.assign(url);
      return;
    }
    // Two or more decks use the existing combined study route.
    event.preventDefault();
    const target = new URL(form.dataset.studyTogetherUrl, window.location.href);
    target.search = '';
    chosen.forEach(box => target.searchParams.append('deck', box.value));
    window.location.assign(target.toString());
  });

  function rememberCheckedBoxes() {
    visibleBoxes().forEach(box => {
      if (box.checked) selectedDecks.set(box.value, optionInfo(box));
    });
  }

  // Remember initial selections so they survive searches and later pages.
  rememberCheckedBoxes();
  // Restore the visible summary after browser back/forward form restoration.
  window.addEventListener('pageshow', () => {
    rememberCheckedBoxes();
    syncSummary();
  });
  syncSummary();
})();
