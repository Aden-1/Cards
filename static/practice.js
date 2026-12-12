// Keep the live activity mounted while removing the surrounding navigation.
(() => {
  const exit = document.querySelector('.focus-exit');
  const theme = document.querySelector('meta[name="theme-color"]');
  const originalColor = theme.content;
  const active = () => document.body.classList.contains('practice-focus');

  function setFocus(enabled) {
    document.body.classList.toggle('practice-focus', enabled);
    exit.hidden = !enabled;
    theme.content = enabled ? getComputedStyle(document.body).backgroundColor : originalColor;
    // Focus the activity so the first keyboard shortcut still reaches the cards.
    const stage = document.querySelector('[data-practice]');
    stage.tabIndex = -1;
    const target = enabled ? stage : document.querySelector('.focus-start');
    target?.focus({preventScroll: true});
    if (enabled) {
      window.scrollTo({top: 0, behavior: 'instant'});
    } else {
      document.querySelector('[data-practice]')?.scrollIntoView({block: 'nearest', behavior: 'instant'});
    }
    // Match calculates its tile widths from the available space.
    window.dispatchEvent(new Event('resize'));
  }

  function bindFocus() {
    const start = document.querySelector('.focus-start');
    if (start) {
      start.hidden = false;
      start.addEventListener('click', () => setFocus(true));
    }
    if (active()) window.scrollTo({top: 0, behavior: 'instant'});
  }

  bindFocus();
  document.addEventListener('masteryUpdated', bindFocus);
  exit.addEventListener('click', () => setFocus(false));
  document.addEventListener('keydown', event => {
    if (active() && event.key === 'Escape') setFocus(false);
  });

  // A review rating reloads the page. Carry focus through that redirect only.
  const review = document.querySelector('section.master-card[data-practice]');
  if (location.hash === '#focus' && document.querySelector('.focus-start')) {
    setFocus(true);
    history.replaceState(history.state, '', location.pathname + location.search);
  }
  review?.addEventListener('submit', event => {
    if (active()) event.target.action += '#focus';
  });

  // Only commit a deliberate horizontal swipe. Ignore taps, scrolling and zooming.
  function bindSwipe(surface, previous, next) {
    if (!surface) return;
    let start;
    surface.addEventListener('touchstart', event => {
      start = event.touches.length === 1 ? event.touches[0] : null;
    }, {passive: true});
    surface.addEventListener('touchcancel', () => { start = null; });
    surface.addEventListener('touchend', event => {
      const origin = start;
      start = null;
      if (!origin || event.touches.length || !window.getSelection().isCollapsed) return;
      const dx = event.changedTouches[0].clientX - origin.clientX;
      const dy = event.changedTouches[0].clientY - origin.clientY;
      if (Math.abs(dx) < 55 || Math.abs(dx) < 2 * Math.abs(dy)) return;
      // Suppress the tap that would otherwise reveal the new card's answer.
      if (event.cancelable) event.preventDefault();
      const control = document.getElementById(dx < 0 ? next : previous);
      control?.click();
    }, {passive: false});
  }
  bindSwipe(document.getElementById('studySection'), 'prevBtn', 'nextBtn');
  bindSwipe(document.getElementById('studyDeckTitle'), 'previousDeck', 'nextDeck');
  document.querySelectorAll('.study-deck-title a').forEach(link => {
    link.addEventListener('click', () => { link.hash = active() ? 'focus' : ''; });
  });
})();
