// Study picker: one selected deck opens that deck, while several study together.
// Selections persist across visual-library pages in sessionStorage.
(() => {
  const form = document.getElementById('studyPickerForm');
  if (!form) return;

  const status = document.getElementById('studyPickerStatus');
  const maxDecks = 20;
  const cards = Array.from(form.querySelectorAll('[data-study-card]'));
  const boxes = Array.from(form.querySelectorAll('input[name="deck"]'));
  const extras = form.querySelector('[data-study-selection-extras]');
  const pickerBody = form.querySelector('.study-picker-body');
  const pickerActions = pickerBody?.querySelector(':scope > .deck-actions');
  const pickerGrid = pickerBody?.querySelector(':scope > .deck-grid');
  const narrowPicker = window.matchMedia('(max-width: 430px)');
  const storageKey = 'cards-study-selection:' + (form.dataset.studyPickerKey || 'guest');
  const currentSlugs = new Set(boxes.map(box => box.value));
  // Keep a deck selected from the server URL while paging, then merge saved picks.
  const selected = new Set(boxes.filter(box => box.checked).map(box => box.value));

  function readSaved() {
    try {
      const raw = sessionStorage.getItem(storageKey);
      if (!raw) return [];
      const saved = JSON.parse(raw);
      if (Array.isArray(saved)) return saved;
      if (saved && Array.isArray(saved.slugs)) return saved.slugs;
    } catch { /* Use the current page selection when storage is disabled. */ }
    return [];
  }

  function saveSelection() {
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(Array.from(selected)));
    } catch { /* Selection still works within this page. */ }
  }

  function clearSaved() {
    try { sessionStorage.removeItem(storageKey); } catch { /* Ignore unavailable storage. */ }
  }

  // Match DOM and visual order so the sticky mobile action follows the cards.
  function syncPickerActionOrder() {
    if (!pickerBody || !pickerActions || !pickerGrid) return;
    if (narrowPicker.matches) pickerBody.appendChild(pickerActions);
    else pickerBody.insertBefore(pickerActions, pickerGrid);
  }
  narrowPicker.addEventListener('change', syncPickerActionOrder);
  syncPickerActionOrder();

  function setStatus(message) {
    if (status && status.textContent !== message) status.textContent = message;
  }

  function syncExtras() {
    if (!extras) return;
    extras.replaceChildren();
    for (const slug of selected) {
      if (currentSlugs.has(slug)) continue;
      const input = document.createElement('input');
      input.type = 'hidden';
      input.name = 'deck';
      input.value = slug;
      extras.appendChild(input);
    }
  }

  function updateSelection() {
    boxes.forEach(box => { box.checked = selected.has(box.value); });
    cards.forEach(card => {
      const box = card.querySelector('input[name="deck"]');
      card.classList.toggle('is-active', Boolean(box && selected.has(box.value)));
    });
    syncExtras();
    if (!selected.size) setStatus('No decks selected');
    else if (selected.size === 1) setStatus('1 deck selected');
    else setStatus(selected.size + ' decks selected');
  }

  const savedSlugs = readSaved();
  savedSlugs.slice(0, maxDecks).forEach(slug => {
    if (selected.size < maxDecks && typeof slug === 'string' && slug) selected.add(slug);
  });
  // Only trust URLs rendered by the server for current-page cards.
  const currentStudyUrls = new Map();
  boxes.forEach(box => {
    const card = box.closest('[data-study-card]');
    if (card?.dataset.studyUrl) currentStudyUrls.set(box.value, card.dataset.studyUrl);
  });

  boxes.forEach(box => {
    box.addEventListener('change', () => {
      if (box.checked) {
        if (selected.size >= maxDecks && !selected.has(box.value)) {
          box.checked = false;
          setStatus('Choose up to ' + maxDecks + ' decks.');
          return;
        }
        selected.add(box.value);
      } else {
        selected.delete(box.value);
      }
      saveSelection();
      updateSelection();
    });
  });

  // Clicking a preview selects it, except when using the checkbox, label or link.
  cards.forEach(card => {
    card.addEventListener('click', event => {
      if (event.target.closest('a, button, input, label')) return;
      const box = card.querySelector('input[name="deck"]');
      if (box) box.click();
    });
  });

  form.addEventListener('submit', event => {
    if (!selected.size) {
      event.preventDefault();
      setStatus('Choose at least one deck to study.');
      boxes[0]?.focus();
      return;
    }
    if (selected.size > maxDecks) {
      event.preventDefault();
      setStatus('Choose up to ' + maxDecks + ' decks.');
      return;
    }
    if (selected.size === 1) {
      event.preventDefault();
      const slug = Array.from(selected)[0];
      clearSaved();
      window.location.assign(
        currentStudyUrls.get(slug) || ('/decks/' + encodeURIComponent(slug) + '/study'),
      );
      return;
    }
    // Multi-deck selections from other pages submit as hidden deck inputs.
    clearSaved();
  });

  // Sync highlights and status if a phone browser restores form state on Back.
  window.addEventListener('pageshow', updateSelection);
  updateSelection();
})();
