// Exercise the real worker without relying on an ordinary browser HTTP cache.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const origin = 'https://cards.example';
const listeners = {};
const assets = ['/static/app.css?v=123', '/static/app.js?v=456', '/static/offline.html?v=789'];
const context = {
  URL, OPTIONAL_ASSETS: ['/static/quiz.js?v=abc'], CORE_ASSETS: assets, VERSION: 'test',
  self: { location: { origin }, addEventListener: (name, handler) => { listeners[name] = handler; } },
  caches: { match: async key => assets.includes(key) ? key : undefined },
  fetch: async () => { throw Error('offline'); },
};
vm.runInNewContext(fs.readFileSync('static/service-worker.js', 'utf8'), context);

async function request(url, mode = 'cors') {
  let result;
  const pending = [];
  listeners.fetch({
    request: { method: 'GET', url: new URL(url, origin).href, mode },
    respondWith(value) { result = value; },
    waitUntil(work) { pending.push(work); },
  });
  // Wait for background writes before simulating the next visit.
  await Promise.all(pending);
  return result;
}

require('node:test')('offline cache only handles known same-origin assets and navigation', async () => {
  assert.equal(await request(assets[1]), assets[1]);
  assert.equal(await request('/static/app.css'), assets[0]);
  assert.equal(await request('/static/app.js?v=old'), undefined);
  assert.equal(await request('https://other.example' + assets[1]), undefined);
  assert.equal(await request('/account', 'navigate'), assets[2]);
  assert.equal(await request('/api/v1/decks'), undefined);
});

require('node:test')('only cache current scripts on demand and skip redirects', async () => {
  const path = context.OPTIONAL_ASSETS[0];
  const saved = new Map();
  context.caches.open = async () => ({ put: (key, value) => saved.set(key, value) });
  context.caches.match = async key => saved.get(key);
  let redirected = true;
  context.fetch = async () => ({
    ok: true, redirected, headers: { get: () => 'text/javascript' }, clone: () => 'cached',
  });
  assert.equal(await request('/static/quiz.js?v=old'), undefined);
  await request(path);
  assert.equal(saved.size, 0);
  redirected = false;
  await request(path);
  assert.equal(await request(path), 'cached');
});
