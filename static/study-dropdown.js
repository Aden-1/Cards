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
  if (!root || !trigger || !menu || !summary) return;

  const maxDecks = Number(form.dataset.maxDecks) || 20;
  const boxes = Array.from(menu.querySelectorAll('input[name="deck"]'));
  const selected = () => boxes.filter(box => box.checked);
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
    const count = selected().length;
    summary.textContent = summaryText(count);
    setStatus(message || (count ? summaryText(count) : 'No decks selected'));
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

  trigger.addEventListener('click', () => setOpen(!isOpen()));
  trigger.addEventListener('keydown', event => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    event.preventDefault();
    setOpen(true);
    const target = event.key === 'ArrowDown' ? boxes[0] : boxes[boxes.length - 1];
    target?.focus();
  });

  menu.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      close();
      trigger.focus();
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const index = boxes.indexOf(document.activeElement);
    if (index < 0) return;
    event.preventDefault();
    let next = index;
    if (event.key === 'ArrowDown') next = (index + 1) % boxes.length;
    else if (event.key === 'ArrowUp') next = (index - 1 + boxes.length) % boxes.length;
    else if (event.key === 'Home') next = 0;
    else if (event.key === 'End') next = boxes.length - 1;
    boxes[next]?.focus();
  });

  boxes.forEach(box => {
    box.addEventListener('change', () => {
      if (box.checked && selected().length > maxDecks) {
        box.checked = false;
        syncSummary('Choose up to ' + maxDecks + ' decks.');
        return;
      }
      syncSummary();
    });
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
    const chosen = selected();
    if (!chosen.length) {
      event.preventDefault();
      syncSummary('Choose at least one deck to study.');
      setOpen(true);
      boxes[0]?.focus();
      return;
    }
    if (chosen.length > maxDecks) {
      event.preventDefault();
      setStatus('Choose up to ' + maxDecks + ' decks.');
      return;
    }
    if (chosen.length === 1) {
      event.preventDefault();
      const box = chosen[0];
      const url = box.dataset.studyUrl || ('/decks/' + encodeURIComponent(box.value) + '/study');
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

  // Restore the visible summary after browser back/forward form restoration.
  window.addEventListener('pageshow', () => syncSummary());
  syncSummary();
})();
