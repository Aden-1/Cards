// Enhance quiz launch timers with minute steppers and a preset dropdown while
// keeping the native seconds input as a no-JavaScript fallback and seconds contract.
(() => {
  const timers = document.querySelectorAll('[data-quiz-timer]');

  timers.forEach((root) => {
    const fallback = root.querySelector('[data-timer-fallback]');
    const fallbackInput = fallback && fallback.querySelector('input[name="time_limit_seconds"]');
    const enhanced = root.querySelector('[data-timer-enhanced]');
    const secondsInput = root.querySelector('[data-timer-seconds]');
    const minutesInput = root.querySelector('[data-timer-minutes]');
    const display = root.querySelector('[data-timer-display]');
    const decrease = root.querySelector('[data-timer-step="-1"]');
    const increase = root.querySelector('[data-timer-step="1"]');
    const toggle = root.querySelector('[data-timer-toggle]');
    const menu = root.querySelector('[data-timer-menu]');
    if (
      !fallback || !fallbackInput || !enhanced || !secondsInput || !minutesInput
      || !display || !decrease || !increase || !toggle || !menu
    ) {
      return;
    }
    const options = Array.from(menu.querySelectorAll('[data-timer-preset]'));
    if (!options.length) {
      return;
    }

    const minMinutes = Number(root.dataset.minMinutes) || 1;
    const maxMinutes = Number(root.dataset.maxMinutes) || 120;
    let minutes = 0;
    const isOpen = () => toggle.getAttribute('aria-expanded') === 'true';

    // Start from a valid whole-minute fallback value when the page reloads.
    const initialSeconds = Number(fallbackInput.value || 0);
    if (
      Number.isInteger(initialSeconds)
      && initialSeconds >= minMinutes * 60
      && initialSeconds <= maxMinutes * 60
      && initialSeconds % 60 === 0
    ) {
      minutes = initialSeconds / 60;
    }

    function formatTimer(value) {
      if (value === 0) return 'No timer';
      return `${value} minute${value === 1 ? '' : 's'}`;
    }

    function syncOptions() {
      options.forEach((option) => {
        option.setAttribute(
          'aria-selected',
          String(Number(option.dataset.timerPreset) === minutes),
        );
      });
    }

    function setOpen(open, focusTarget) {
      toggle.setAttribute('aria-expanded', String(open));
      menu.hidden = !open;
      root.classList.toggle('is-open', open);
      if (open) {
        syncOptions();
        if (focusTarget) focusTarget.focus({ preventScroll: true });
      }
    }

    function close() {
      if (isOpen()) setOpen(false);
    }

    function render(syncInput = true) {
      // Keep the hidden field in seconds so the server contract stays unchanged.
      secondsInput.value = String(minutes * 60);
      if (syncInput) {
        minutesInput.value = String(minutes);
      }
      display.textContent = formatTimer(minutes);
      decrease.disabled = minutes === 0;
      increase.disabled = minutes >= maxMinutes;
      syncOptions();
    }

    function clampMinutes(value) {
      const number = Number(value);
      if (value === '' || !Number.isFinite(number) || number <= 0) {
        return 0;
      }
      return Math.min(maxMinutes, Math.max(minMinutes, Math.round(number)));
    }

    function setMinutes(value) {
      minutes = clampMinutes(value);
      render();
    }

    decrease.addEventListener('click', () => {
      if (minutes === 0) return;
      // Stepping below the shortest timed quiz returns to untimed.
      setMinutes(minutes <= minMinutes ? 0 : minutes - 1);
    });
    increase.addEventListener('click', () => {
      setMinutes(minutes === 0 ? minMinutes : minutes + 1);
    });

    // Keyboard entry updates the seconds field live; blur/change normalizes bounds.
    minutesInput.addEventListener('input', () => {
      minutes = clampMinutes(minutesInput.value);
      render(false);
    });
    minutesInput.addEventListener('change', () => setMinutes(minutesInput.value));

    // Preset dropdown stays keyboard accessible without replacing the steppers.
    toggle.addEventListener('click', () => setOpen(!isOpen()));
    toggle.addEventListener('keydown', (event) => {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
      event.preventDefault();
      setOpen(true);
      const selected = options.find(
        (option) => Number(option.dataset.timerPreset) === minutes,
      );
      const target = event.key === 'ArrowDown'
        ? (selected || options[0])
        : options[options.length - 1];
      target?.focus({ preventScroll: true });
    });

    options.forEach((option) => {
      option.addEventListener('click', () => {
        setMinutes(Number(option.dataset.timerPreset));
        close();
        toggle.focus({ preventScroll: true });
      });
    });

    menu.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
        toggle.focus({ preventScroll: true });
        return;
      }
      if (event.key === 'Tab') {
        close();
        return;
      }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
      const index = options.indexOf(document.activeElement);
      if (index < 0) return;
      event.preventDefault();
      let next = index;
      if (event.key === 'ArrowDown') next = (index + 1) % options.length;
      else if (event.key === 'ArrowUp') next = (index - 1 + options.length) % options.length;
      else if (event.key === 'Home') next = 0;
      else if (event.key === 'End') next = options.length - 1;
      options[next]?.focus({ preventScroll: true });
    });

    // Close outside clicks, Tab focus loss, or Escape without trapping focus.
    const closeOutside = (event) => {
      if (isOpen() && !root.contains(event.target)) close();
    };
    document.addEventListener('pointerdown', closeOutside);
    document.addEventListener('click', closeOutside);
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || !isOpen()) return;
      event.preventDefault();
      close();
      toggle.focus({ preventScroll: true });
    });
    root.addEventListener('focusout', (event) => {
      if (isOpen() && !root.contains(event.relatedTarget)) close();
    });

    // Disable the fallback so only the enhanced seconds field submits.
    fallback.querySelectorAll('input, select, button, textarea').forEach((control) => {
      control.disabled = true;
    });
    fallback.hidden = true;
    secondsInput.name = 'time_limit_seconds';
    enhanced.hidden = false;
    render();
  });
})();
