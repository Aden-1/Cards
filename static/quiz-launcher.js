// Enhance quiz launch timers with minute steppers while keeping the native
// seconds input as a no-JavaScript fallback and preserving the seconds contract.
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
    if (
      !fallback || !fallbackInput || !enhanced || !secondsInput || !minutesInput
      || !display || !decrease || !increase
    ) {
      return;
    }

    const minMinutes = Number(root.dataset.minMinutes) || 1;
    const maxMinutes = Number(root.dataset.maxMinutes) || 30;
    let minutes = 0;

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

    function render(syncInput = true) {
      // Keep the hidden field in seconds so the server contract stays unchanged.
      secondsInput.value = String(minutes * 60);
      if (syncInput) {
        minutesInput.value = String(minutes);
      }
      display.textContent = formatTimer(minutes);
      decrease.disabled = minutes === 0;
      increase.disabled = minutes === maxMinutes;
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
