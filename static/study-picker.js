// Study picker: one checked deck opens that deck; two or more submit to study together.
(() => {
  const form = document.getElementById('studyPickerForm');
  if (!form) return;

  const status = document.getElementById('studyPickerStatus');
  const maxDecks = 20;
  const boxes = Array.from(form.querySelectorAll('input[name="deck"]'));

  function selectedBoxes() {
    return boxes.filter(box => box.checked);
  }

  function setStatus(message) {
    if (status) status.textContent = message;
  }

  function updateSelection() {
    const selected = selectedBoxes();
    // Reuse the existing selected card styling from app.css.
    boxes.forEach(box => {
      const card = box.closest('[data-study-card]');
      if (card) card.classList.toggle('is-active', box.checked);
    });
    if (!selected.length) setStatus('No decks selected');
    else if (selected.length === 1) setStatus('1 deck selected');
    else setStatus(selected.length + ' decks selected');
  }

  boxes.forEach(box => {
    box.addEventListener('change', () => {
      if (box.checked && selectedBoxes().length > maxDecks) {
        box.checked = false;
        setStatus('Choose up to ' + maxDecks + ' decks.');
        return;
      }
      updateSelection();
    });
  });

  // Clicking a preview selects it, except when using the checkbox, label or link.
  form.querySelectorAll('[data-study-card]').forEach(card => {
    card.addEventListener('click', event => {
      if (event.target.closest('a, button, input, label')) return;
      const box = card.querySelector('input[name="deck"]');
      if (box) box.click();
    });
  });

  form.addEventListener('submit', event => {
    const selected = selectedBoxes();
    if (!selected.length) {
      event.preventDefault();
      setStatus('Choose at least one deck to study.');
      boxes[0]?.focus();
      return;
    }
    if (selected.length > maxDecks) {
      event.preventDefault();
      setStatus('Choose up to ' + maxDecks + ' decks.');
      return;
    }
    if (selected.length === 1) {
      // Use the same permanent link as the card's Study action.
      event.preventDefault();
      window.location.assign(selected[0].closest('[data-study-card]').querySelector('a').href);
    }
  });

  updateSelection();
})();
