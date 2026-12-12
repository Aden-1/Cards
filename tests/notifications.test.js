const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

// Exercise the shared notification code with a controllable clock.
function notifications() {
  const notices = [];
  const timers = [];
  const stack = {
    append(node) { notices.push(node); },
    prepend(node) { notices.unshift(node); },
  };
  const document = {
    documentElement: { setAttribute() {} },
    addEventListener() {},
    getElementById(id) { return id === 'cardsNotices' ? stack : null; },
    createElement() {
      return {
        style: {},
        setAttribute(key, value) { this[key] = value; },
        addEventListener(key, callback) { this[key] = callback; },
        append(...children) { this.children = children; },
        remove() { notices.splice(notices.indexOf(this), 1); },
      };
    },
  };
  const window = {};
  const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'app.js'), 'utf8');
  vm.runInNewContext(source, {
    document, window, HTMLFormElement: class {},
    setTimeout(callback) { timers.push(callback); },
  });
  return { app: window.cardsApp, notices, timers };
}

test('only success messages expire, and dismissed errors do not submit anything', () => {
  const { app, notices, timers } = notifications();
  app.showToast('Could not save', 'error');
  app.showToast('Another action succeeded', 'success');
  assert.equal(timers.length, 1);
  // Run both the delayed fade and the subsequent removal.
  timers.shift()();
  timers.shift()();
  assert.equal(notices.length, 1);
  const [text, dismiss] = notices[0].children;
  assert.equal(text.role, 'alert');
  assert.equal(text.textContent, 'Could not save');
  assert.equal(dismiss.type, 'button');
  dismiss.click();
  assert.equal(notices.length, 0);
});

test('retrying one action neither duplicates its error nor clears unrelated errors', () => {
  const { app, notices, timers } = notifications();
  app.showError('Copy failed', 'clipboard');
  app.showError('Save failed', 'star');
  app.showError('Save still failed', 'star');
  assert.equal(notices.length, 2);
  assert.equal(timers.length, 0);
  app.clearError('star');
  assert.equal(notices.length, 1);
  assert.equal(notices[0].children[0].textContent, 'Copy failed');
});
