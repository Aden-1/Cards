// The named inputs in the chooser are the source of truth for both views.
(() => {
  const form = document.querySelector('[data-collection-study-form]');
  if (!form) return;
  const inputs = Array.from(form.querySelectorAll('[name="deck"]'));
  const chosen = () => inputs.filter(input => input.checked);
  const previews = document.querySelectorAll('[data-collection-preview]');
  const status = form.querySelector('[data-collection-study-status]');
  const start = form.querySelector('[data-collection-start]');

  function refresh() {
    const selected = new Set(chosen().map(input => input.value));
    for (const preview of previews) {
      const active = selected.has(preview.dataset.collectionPreview);
      preview.classList.toggle('is-selected', active);
      preview.querySelector('[data-collection-preview-toggle]').checked = active;
    }
    start.disabled = !selected.size;
    status.textContent = selected.size
      ? selected.size + (selected.size === 1 ? ' deck selected' : ' decks selected')
      : 'Select one or more decks to start learning.';
  }

  for (const input of inputs) {
    input.addEventListener('change', () => {
      if (chosen().length > 20) {
        input.checked = false;
        refresh();
        status.textContent = 'Choose up to 20 decks.';
      } else {
        refresh();
      }
    });
  }

  for (const preview of previews) {
    const input = inputs.find(item => item.value === preview.dataset.collectionPreview);
    const toggle = preview.querySelector('[data-collection-preview-toggle]');
    toggle.addEventListener('change', () => input.click());
    preview.addEventListener('click', event => {
      // Keep links, bookmarks and copy buttons independent of deck selection.
      if (!event.target.closest('a, button, form, label, input, summary')) input.click();
    });
  }

  form.addEventListener('submit', event => {
    const selected = chosen();
    if (selected.length > 1) return;
    event.preventDefault();
    if (selected.length) window.location.assign(selected[0].dataset.studyUrl);
  });
  window.addEventListener('pageshow', refresh);
  refresh();
})();
