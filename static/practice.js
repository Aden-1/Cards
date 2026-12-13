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
    if (stage) stage.tabIndex = -1;
    const target = enabled ? stage : document.querySelector('.focus-start');
    target?.focus({preventScroll: true});
    if (enabled) {
      window.scrollTo({top: 0, behavior: 'instant'});
    } else {
      // Leaving focus should also stick when the learner refreshes this deck.
      if (location.hash === '#focus') {
        history.replaceState(history.state, '', location.pathname + location.search);
      }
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
  // Deck navigation adds this fragment only when the previous deck was focused.
  if (location.hash === '#focus' && document.querySelector('.flash-stage .focus-start')) {
    setFocus(true);
  }
  exit.addEventListener('click', () => setFocus(false));
  document.addEventListener('keydown', event => {
    if (active() && event.key === 'Escape') setFocus(false);
  });

  // Review ratings replace the active card while keeping focus mode on.
  document.addEventListener('cardsUpdated', () => {
    if (document.querySelector('[data-practice]')) bindFocus();
    else if (active()) setFocus(false);
  });

  // Ratings replace the card through AJAX. Delegate clicks so the next card works too.
  document.addEventListener('click', event => {
    const card = event.target.closest('#masteryAnswerCard');
    if (!card) return;
    const answers = card.querySelector('#masteryAnswerContent');
    const reveal = answers.hidden;
    answers.hidden = !reveal;
    card.querySelector('.reveal-hint').hidden = reveal;
    card.setAttribute('aria-expanded', String(reveal));
    card.classList.toggle('answer-visible', reveal);
  });

  function showPracticePanel() {
    if (active() || !window.matchMedia('(max-width: 960px)').matches) return;
    const panel = document.querySelector('.practice-panel');
    if (!panel) return;
    // Keep a newly opened exam plan visible, including its timer and date controls.
    const exam = location.hash === '#mastery-practice' ? null : document.querySelector('#mastery-sidebar details[open]');
    (exam || panel).scrollIntoView({block: 'start', behavior: 'instant'});
  }
  window.addEventListener('load', () => requestAnimationFrame(showPracticePanel));
  document.addEventListener('cardsUpdated', () => requestAnimationFrame(showPracticePanel));

  // Keep card actions in the phone reader, with deck settings a scroll above.
  const reader = document.querySelector('.study-reader');
  if (reader) {
    const phone = window.matchMedia('(max-width: 768px), (max-height: 500px) and (pointer: coarse)');
    const mode = document.getElementById('practiceMode');
    const controls = document.querySelector('.study-navigation');
    const response = document.querySelector('.study-response');

    function layoutCards() {
      const reading = phone.matches && mode.value === 'flip';
      document.body.classList.toggle('mobile-flashcards', reading);
      if (reading) {
        reader.querySelector('.study-reader-hint').before(controls);
      } else {
        response.after(controls);
      }
    }

    function showCards() {
      if (document.body.classList.contains('mobile-flashcards')) {
        reader.scrollIntoView({block: 'start', behavior: 'instant'});
      }
    }

    // Keep the feedback launcher available above the cards without covering answers.
    const observer = new IntersectionObserver(([entry]) => {
      document.body.classList.toggle('reading-cards', !entry.isIntersecting);
    });
    observer.observe(document.querySelector('.study-settings'));
    phone.addEventListener('change', layoutCards);
    mode.addEventListener('change', () => {
      layoutCards();
      showCards();
    });
    document.addEventListener('DOMContentLoaded', () => {
      // The page restores its saved study mode before choosing the initial position.
      layoutCards();
    });
    // Wait for the mobile menu and restored deck picker to finish sizing.
    window.addEventListener('load', () => {
      if (!location.hash || location.hash === '#focus') requestAnimationFrame(showCards);
    });
    document.querySelector('.focus-start').addEventListener('click', showCards);
    // Changing cards returns to the prompt. Revealing a long answer keeps its place.
    controls.addEventListener('click', event => {
      if (event.target.id === 'prevBtn' || event.target.id === 'nextBtn') showCards();
    });
  }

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
