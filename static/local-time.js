// Localize server-rendered UTC timestamps and date-only values in <time> elements.
(function () {
  var timeSelector = 'time[data-local-time]';
  var dateSelector = 'time[data-local-date]';

  function parseUtcTimestamp(raw) {
    var value = raw.trim();
    // Ignore date-only or other values that are not timestamps.
    if (!/[T ]\d{1,2}:\d{2}/.test(value)) return null;
    // Naive server timestamps are UTC, never the browser's local clock time.
    if (!/([zZ]|[+-]\d{2}:?\d{2})$/.test(value)) {
      value = value.replace(' ', 'T') + 'Z';
    } else {
      // Normalize space-separated timestamps even when an offset is present.
      value = value.replace(' ', 'T');
    }
    // Normalize fractional seconds to the milliseconds accepted by Date parsing.
    value = value.replace(/(\.\d+)/, function (fraction) {
      return (fraction + '000').slice(0, 4);
    });
    var parsed = new Date(value);
    return isNaN(parsed.getTime()) ? null : parsed;
  }

  function parseUtcDate(raw) {
    var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw.trim());
    if (!match) return null;
    var year = Number(match[1]);
    var month = Number(match[2]);
    var day = Number(match[3]);
    // Format with UTC so a calendar date never shifts to another day.
    var parsed = new Date(Date.UTC(year, month - 1, day));
    // Reject dates that JavaScript would silently roll into another month.
    if (isNaN(parsed.getTime()) || parsed.getUTCFullYear() !== year ||
        parsed.getUTCMonth() !== month - 1 || parsed.getUTCDate() !== day) {
      return null;
    }
    return parsed;
  }

  function saveFallback(element) {
    var fallback = element.dataset.utcFallback || element.textContent.trim();
    element.dataset.utcFallback = fallback;
    return fallback;
  }

  function formatTimestamp(element) {
    // Leave already localized elements untouched.
    if (element.dataset.localized === 'true') return;
    var parsed = parseUtcTimestamp(element.getAttribute('datetime') || '');
    if (!parsed) return;
    var fallback = saveFallback(element);
    if (typeof Intl === 'undefined' || !Intl.DateTimeFormat) return;

    try {
      element.textContent = new Intl.DateTimeFormat(undefined, {
        dateStyle: 'medium',
        timeStyle: 'short'
      }).format(parsed);
      element.title = fallback;
      element.dataset.localized = 'true';
    } catch (error) {
      // Restore the readable UTC fallback if locale formatting fails.
      element.textContent = fallback;
    }
  }

  function formatDate(element) {
    if (element.dataset.localized === 'true') return;
    var parsed = parseUtcDate(element.getAttribute('datetime') || '');
    if (!parsed) return;
    var fallback = saveFallback(element);
    if (typeof Intl === 'undefined' || !Intl.DateTimeFormat) return;

    try {
      element.textContent = new Intl.DateTimeFormat(undefined, {
        dateStyle: 'medium',
        timeZone: 'UTC'
      }).format(parsed);
      element.title = fallback;
      element.dataset.localized = 'true';
    } catch (error) {
      element.textContent = fallback;
    }
  }

  function localizeTimes(root) {
    var scope = root && root.querySelectorAll ? root : document;
    if (scope.matches && scope.matches(timeSelector)) formatTimestamp(scope);
    if (scope.matches && scope.matches(dateSelector)) formatDate(scope);
    scope.querySelectorAll(timeSelector).forEach(formatTimestamp);
    scope.querySelectorAll(dateSelector).forEach(formatDate);
  }

  window.cardsLocalTime = { localize: localizeTimes };

  // Server-rendered pages and AJAX-updated sections both use this localizer.
  document.addEventListener('cardsUpdated', function () {
    localizeTimes(document);
  });
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      localizeTimes(document);
    });
  } else {
    localizeTimes(document);
  }
})();
